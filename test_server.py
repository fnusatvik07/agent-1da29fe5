import json
import os
import sqlite3

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from server import mcp


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    """Provide a fresh SQLite database for each test."""
    db_path = str(tmp_path / "test.db")
    monkeypatch.setenv("SQLITE_DB_PATH", db_path)
    return db_path


# ── Helper ──


async def call(client, tool, args=None):
    """Call a tool and return the parsed text content."""
    result = await client.call_tool(tool, args or {})
    if not result.content:
        return "[]"
    return result.content[0].text


async def call_json(client, tool, args=None):
    """Call a tool and return parsed JSON from text content."""
    text = await call(client, tool, args)
    return json.loads(text)


USERS_COLUMNS = [
    {"name": "id", "type": "INTEGER", "primary_key": True},
    {"name": "name", "type": "TEXT", "not_null": True},
    {"name": "email", "type": "TEXT"},
]


# ── Table Management Tests (6) ──


@pytest.mark.asyncio
async def test_create_table_and_list():
    """Test 1: create_table → verify table exists via list_tables."""
    async with Client(mcp) as client:
        await call(client, "create_table", {
            "table_name": "users",
            "columns": USERS_COLUMNS,
        })
        tables = json.loads(await call(client, "list_tables"))
        assert "users" in tables


@pytest.mark.asyncio
async def test_create_table_all_options():
    """Test 2: create_table with all column options (primary_key, not_null, default)."""
    async with Client(mcp) as client:
        columns = [
            {"name": "id", "type": "INTEGER", "primary_key": True},
            {"name": "name", "type": "TEXT", "not_null": True},
            {"name": "status", "type": "TEXT", "default": "active"},
            {"name": "score", "type": "REAL", "default": 0.0},
        ]
        result = await call(client, "create_table", {
            "table_name": "items",
            "columns": columns,
        })
        assert "created successfully" in result

        schema = json.loads(await call(client, "describe_table", {"table_name": "items"}))
        # Verify primary_key
        id_col = next(c for c in schema if c["name"] == "id")
        assert id_col["primary_key"] is True
        # Verify not_null
        name_col = next(c for c in schema if c["name"] == "name")
        assert name_col["notnull"] is True
        # Verify default
        status_col = next(c for c in schema if c["name"] == "status")
        assert status_col["default_value"] == "'active'"


@pytest.mark.asyncio
async def test_duplicate_table_error():
    """Test 3: ToolError on duplicate table creation."""
    async with Client(mcp) as client:
        await call(client, "create_table", {
            "table_name": "users",
            "columns": USERS_COLUMNS,
        })
        with pytest.raises(Exception, match="already exists"):
            await call(client, "create_table", {
                "table_name": "users",
                "columns": USERS_COLUMNS,
            })


@pytest.mark.asyncio
async def test_describe_table():
    """Test 4: describe_table returns correct schema info."""
    async with Client(mcp) as client:
        await call(client, "create_table", {
            "table_name": "users",
            "columns": USERS_COLUMNS,
        })
        schema = json.loads(await call(client, "describe_table", {"table_name": "users"}))
        assert len(schema) == 3
        names = [c["name"] for c in schema]
        assert names == ["id", "name", "email"]
        assert schema[0]["type"] == "INTEGER"
        assert schema[0]["primary_key"] is True
        assert schema[1]["notnull"] is True


@pytest.mark.asyncio
async def test_drop_table():
    """Test 5: drop_table removes the table."""
    async with Client(mcp) as client:
        await call(client, "create_table", {
            "table_name": "users",
            "columns": USERS_COLUMNS,
        })
        result = await call(client, "drop_table", {"table_name": "users"})
        assert "dropped" in result
        tables = json.loads(await call(client, "list_tables"))
        assert "users" not in tables


@pytest.mark.asyncio
async def test_describe_drop_nonexistent():
    """Test 6: ToolError on describe/drop for non-existent table."""
    async with Client(mcp) as client:
        with pytest.raises(Exception, match="does not exist"):
            await call(client, "describe_table", {"table_name": "nonexistent"})
        with pytest.raises(Exception, match="does not exist"):
            await call(client, "drop_table", {"table_name": "nonexistent"})


# ── CRUD Tests (8) ──


async def _setup_users(client):
    """Helper: create users table and return."""
    await call(client, "create_table", {
        "table_name": "users",
        "columns": USERS_COLUMNS,
    })


@pytest.mark.asyncio
async def test_insert_row_and_query():
    """Test 7: insert_row → verify via query tool."""
    async with Client(mcp) as client:
        await _setup_users(client)
        result = await call(client, "insert_row", {
            "table_name": "users",
            "data": {"name": "Alice", "email": "alice@example.com"},
        })
        assert "Inserted row" in result

        rows = json.loads(await call(client, "query", {
            "sql": "SELECT * FROM users",
        }))
        assert len(rows) == 1
        assert rows[0]["name"] == "Alice"
        assert rows[0]["email"] == "alice@example.com"


@pytest.mark.asyncio
async def test_insert_rows_batch():
    """Test 8: insert_rows (batch) → verify count matches."""
    async with Client(mcp) as client:
        await _setup_users(client)
        result = await call(client, "insert_rows", {
            "table_name": "users",
            "rows": [
                {"name": "Alice", "email": "a@a.com"},
                {"name": "Bob", "email": "b@b.com"},
                {"name": "Charlie", "email": "c@c.com"},
            ],
        })
        assert "3 rows" in result

        rows = json.loads(await call(client, "query", {
            "sql": "SELECT * FROM users",
        }))
        assert len(rows) == 3


@pytest.mark.asyncio
async def test_query_where_with_params():
    """Test 9: query with WHERE clause and bind params."""
    async with Client(mcp) as client:
        await _setup_users(client)
        await call(client, "insert_rows", {
            "table_name": "users",
            "rows": [
                {"name": "Alice", "email": "a@a.com"},
                {"name": "Bob", "email": "b@b.com"},
            ],
        })
        rows = json.loads(await call(client, "query", {
            "sql": "SELECT * FROM users WHERE name = ?",
            "params": ["Bob"],
        }))
        assert len(rows) == 1
        assert rows[0]["name"] == "Bob"


@pytest.mark.asyncio
async def test_query_rejects_non_select():
    """Test 10: query rejects non-SELECT statements."""
    async with Client(mcp) as client:
        for stmt in [
            "INSERT INTO users VALUES (1, 'x', 'x')",
            "UPDATE users SET name='x'",
            "DELETE FROM users",
            "DROP TABLE users",
        ]:
            with pytest.raises(Exception, match="(?i)select|disallowed"):
                await call(client, "query", {"sql": stmt})


@pytest.mark.asyncio
async def test_update_rows():
    """Test 11: update_rows → verify changed values via query."""
    async with Client(mcp) as client:
        await _setup_users(client)
        await call(client, "insert_row", {
            "table_name": "users",
            "data": {"name": "Alice", "email": "old@a.com"},
        })
        result = await call(client, "update_rows", {
            "table_name": "users",
            "data": {"email": "new@a.com"},
            "where": "name = ?",
            "params": ["Alice"],
        })
        assert "Updated 1 rows" in result

        rows = json.loads(await call(client, "query", {
            "sql": "SELECT email FROM users WHERE name = 'Alice'",
        }))
        assert rows[0]["email"] == "new@a.com"


@pytest.mark.asyncio
async def test_update_rows_no_where():
    """Test 12: update_rows ToolError when no WHERE clause."""
    async with Client(mcp) as client:
        with pytest.raises(Exception, match="(?i)where"):
            await call(client, "update_rows", {
                "table_name": "users",
                "data": {"name": "x"},
                "where": "",
            })


@pytest.mark.asyncio
async def test_delete_rows():
    """Test 13: delete_rows → verify row removed via query."""
    async with Client(mcp) as client:
        await _setup_users(client)
        await call(client, "insert_rows", {
            "table_name": "users",
            "rows": [
                {"name": "Alice", "email": "a@a.com"},
                {"name": "Bob", "email": "b@b.com"},
            ],
        })
        result = await call(client, "delete_rows", {
            "table_name": "users",
            "where": "name = ?",
            "params": ["Alice"],
        })
        assert "Deleted 1 rows" in result

        rows = json.loads(await call(client, "query", {
            "sql": "SELECT * FROM users",
        }))
        assert len(rows) == 1
        assert rows[0]["name"] == "Bob"


@pytest.mark.asyncio
async def test_delete_rows_no_where():
    """Test 14: delete_rows ToolError when no WHERE clause."""
    async with Client(mcp) as client:
        with pytest.raises(Exception, match="(?i)where"):
            await call(client, "delete_rows", {
                "table_name": "users",
                "where": "",
            })


# ── Resource Tests (4) ──


@pytest.mark.asyncio
async def test_resource_tables():
    """Test 15: db://tables returns table list after creating tables."""
    async with Client(mcp) as client:
        # Empty initially
        result = await client.read_resource("db://tables")
        tables = json.loads(result[0].text)
        assert tables == []

        await call(client, "create_table", {
            "table_name": "users",
            "columns": USERS_COLUMNS,
        })
        result = await client.read_resource("db://tables")
        tables = json.loads(result[0].text)
        assert "users" in tables


@pytest.mark.asyncio
async def test_resource_schema():
    """Test 16: db://tables/{name}/schema returns correct schema JSON."""
    async with Client(mcp) as client:
        await call(client, "create_table", {
            "table_name": "users",
            "columns": USERS_COLUMNS,
        })
        result = await client.read_resource("db://tables/users/schema")
        schema = json.loads(result[0].text)
        assert len(schema) == 3
        names = [c["name"] for c in schema]
        assert names == ["id", "name", "email"]


@pytest.mark.asyncio
async def test_resource_count():
    """Test 17: db://tables/{name}/count returns correct row count."""
    async with Client(mcp) as client:
        await call(client, "create_table", {
            "table_name": "users",
            "columns": USERS_COLUMNS,
        })
        await call(client, "insert_rows", {
            "table_name": "users",
            "rows": [
                {"name": "Alice", "email": "a@a.com"},
                {"name": "Bob", "email": "b@b.com"},
                {"name": "Charlie", "email": "c@c.com"},
            ],
        })
        result = await client.read_resource("db://tables/users/count")
        data = json.loads(result[0].text)
        assert data["table"] == "users"
        assert data["count"] == 3


@pytest.mark.asyncio
async def test_resource_stats():
    """Test 18: db://stats returns file size, table count, total rows."""
    async with Client(mcp) as client:
        await call(client, "create_table", {
            "table_name": "users",
            "columns": USERS_COLUMNS,
        })
        await call(client, "insert_rows", {
            "table_name": "users",
            "rows": [
                {"name": "Alice", "email": "a@a.com"},
                {"name": "Bob", "email": "b@b.com"},
            ],
        })
        result = await client.read_resource("db://stats")
        stats = json.loads(result[0].text)
        assert stats["file_size_bytes"] > 0
        assert stats["table_count"] == 1
        assert stats["total_rows"] == 2


# ── Edge Case Tests (4) ──


@pytest.mark.asyncio
async def test_query_limit_1000():
    """Test 19: query result limit — insert 1001+ rows, verify max 1000 returned."""
    async with Client(mcp) as client:
        await call(client, "create_table", {
            "table_name": "big",
            "columns": [
                {"name": "id", "type": "INTEGER", "primary_key": True},
                {"name": "val", "type": "TEXT"},
            ],
        })
        # Insert 1005 rows in batches
        batch = [{"val": f"row_{i}"} for i in range(1005)]
        await call(client, "insert_rows", {
            "table_name": "big",
            "rows": batch,
        })
        rows = json.loads(await call(client, "query", {
            "sql": "SELECT * FROM big",
        }))
        assert len(rows) == 1000


@pytest.mark.asyncio
async def test_wal_mode(fresh_db):
    """Test 20: WAL mode is enabled."""
    async with Client(mcp) as client:
        # Create a table to force DB initialization with WAL
        await call(client, "create_table", {
            "table_name": "wal_test",
            "columns": [{"name": "id", "type": "INTEGER"}],
        })

    # Open a direct sqlite3 connection to verify WAL mode
    conn = sqlite3.connect(fresh_db)
    mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    conn.close()
    assert mode == "wal"


@pytest.mark.asyncio
async def test_empty_table_query():
    """Test 21: empty table query returns empty list."""
    async with Client(mcp) as client:
        await call(client, "create_table", {
            "table_name": "empty",
            "columns": [{"name": "id", "type": "INTEGER"}],
        })
        rows = json.loads(await call(client, "query", {
            "sql": "SELECT * FROM empty",
        }))
        assert rows == []


@pytest.mark.asyncio
async def test_insert_missing_required_column():
    """Test 22: insert with missing required column raises ToolError."""
    async with Client(mcp) as client:
        await call(client, "create_table", {
            "table_name": "strict",
            "columns": [
                {"name": "id", "type": "INTEGER", "primary_key": True},
                {"name": "name", "type": "TEXT", "not_null": True},
            ],
        })
        # Insert without the required 'name' column
        with pytest.raises(Exception, match="(?i)integrity|not null|error"):
            await call(client, "insert_row", {
                "table_name": "strict",
                "data": {"id": 1},
            })
