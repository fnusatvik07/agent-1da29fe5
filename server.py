import json
import os
import sqlite3
from pathlib import Path

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError

mcp = FastMCP(
    name="SQLite MCP Server",
    instructions="A database server for SQLite. Use tools to create tables, query data, insert/update/delete rows.",
)

VALID_TYPES = {"TEXT", "INTEGER", "REAL", "BLOB", "BOOLEAN", "DATETIME"}


def get_db_path() -> str:
    """Get the database path from env var or default, ensuring directory exists."""
    db_path = os.environ.get("SQLITE_DB_PATH", "data/database.db")
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    return db_path


def get_connection() -> sqlite3.Connection:
    """Get a SQLite connection with WAL mode and dict row factory."""
    conn = sqlite3.connect(get_db_path())
    conn.execute("PRAGMA journal_mode=WAL")
    conn.row_factory = sqlite3.Row
    return conn


# ── Table Management Tools ──


@mcp.tool
def create_table(table_name: str, columns: list[dict]) -> str:
    """Create a new table with the specified columns.

    Each column dict should have 'name' and 'type' (TEXT, INTEGER, REAL, BLOB, BOOLEAN, DATETIME).
    Optional keys: 'primary_key' (bool), 'not_null' (bool), 'default' (any value).
    """
    conn = get_connection()
    try:
        # Check if table already exists
        existing = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (table_name,),
        ).fetchone()
        if existing:
            raise ToolError(f"Table '{table_name}' already exists")

        col_defs = []
        for col in columns:
            col_type = col["type"].upper()
            if col_type not in VALID_TYPES:
                raise ToolError(
                    f"Invalid column type '{col_type}'. Must be one of: {', '.join(sorted(VALID_TYPES))}"
                )
            parts = [col["name"], col_type]
            if col.get("primary_key"):
                parts.append("PRIMARY KEY")
            if col.get("not_null"):
                parts.append("NOT NULL")
            if "default" in col:
                default_val = col["default"]
                if isinstance(default_val, str):
                    parts.append(f"DEFAULT '{default_val}'")
                else:
                    parts.append(f"DEFAULT {default_val}")
            col_defs.append(" ".join(parts))

        sql = f"CREATE TABLE [{table_name}] ({', '.join(col_defs)})"
        conn.execute(sql)
        conn.commit()
        return f"Table '{table_name}' created successfully. SQL: {sql}"
    finally:
        conn.close()


@mcp.tool
def list_tables() -> list[str]:
    """List all tables in the database."""
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        ).fetchall()
        return [row["name"] for row in rows]
    finally:
        conn.close()


@mcp.tool
def describe_table(table_name: str) -> list[dict]:
    """Describe the schema of a table, returning column details.

    Returns a list of column info dicts with: name, type, notnull, default_value, primary_key.
    """
    conn = get_connection()
    try:
        # Check table exists
        existing = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (table_name,),
        ).fetchone()
        if not existing:
            raise ToolError(f"Table '{table_name}' does not exist")

        rows = conn.execute(f"PRAGMA table_info([{table_name}])").fetchall()
        return [
            {
                "name": row["name"],
                "type": row["type"],
                "notnull": bool(row["notnull"]),
                "default_value": row["dflt_value"],
                "primary_key": bool(row["pk"]),
            }
            for row in rows
        ]
    finally:
        conn.close()


@mcp.tool
def drop_table(table_name: str) -> str:
    """Drop (delete) a table from the database.

    Raises an error if the table does not exist.
    """
    conn = get_connection()
    try:
        existing = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (table_name,),
        ).fetchone()
        if not existing:
            raise ToolError(f"Table '{table_name}' does not exist")

        conn.execute(f"DROP TABLE [{table_name}]")
        conn.commit()
        return f"Table '{table_name}' dropped successfully"
    finally:
        conn.close()


# ── CRUD Tools ──


@mcp.tool
def insert_row(table_name: str, data: dict) -> str:
    """Insert a single row into a table.

    Params: table_name — target table, data — dict mapping column names to values.
    Returns the inserted row ID.
    """
    conn = get_connection()
    try:
        existing = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (table_name,),
        ).fetchone()
        if not existing:
            raise ToolError(f"Table '{table_name}' does not exist")

        columns = list(data.keys())
        placeholders = ", ".join(["?"] * len(columns))
        col_names = ", ".join(columns)
        values = [data[c] for c in columns]

        cursor = conn.execute(
            f"INSERT INTO [{table_name}] ({col_names}) VALUES ({placeholders})",
            values,
        )
        conn.commit()
        return f"Inserted row with ID {cursor.lastrowid} into '{table_name}'"
    except sqlite3.IntegrityError as e:
        raise ToolError(f"Integrity error: {e}")
    finally:
        conn.close()


@mcp.tool
def insert_rows(table_name: str, rows: list[dict]) -> str:
    """Insert multiple rows into a table using batch insert.

    Params: table_name — target table, rows — list of dicts mapping column names to values.
    Returns count of inserted rows.
    """
    conn = get_connection()
    try:
        existing = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
            (table_name,),
        ).fetchone()
        if not existing:
            raise ToolError(f"Table '{table_name}' does not exist")

        if not rows:
            return "Inserted 0 rows"

        columns = list(rows[0].keys())
        placeholders = ", ".join(["?"] * len(columns))
        col_names = ", ".join(columns)
        values_list = [[row[c] for c in columns] for row in rows]

        conn.executemany(
            f"INSERT INTO [{table_name}] ({col_names}) VALUES ({placeholders})",
            values_list,
        )
        conn.commit()
        return f"Inserted {len(rows)} rows into '{table_name}'"
    except sqlite3.IntegrityError as e:
        raise ToolError(f"Integrity error: {e}")
    finally:
        conn.close()


@mcp.tool
def query(sql: str, params: list | None = None) -> list[dict]:
    """Execute a SELECT query and return results as a list of dicts.

    Only SELECT statements are allowed. Results are limited to 1000 rows.
    Use optional params list for bind parameters in WHERE clauses.
    """
    stripped = sql.strip().upper()
    if not stripped.startswith("SELECT"):
        raise ToolError(
            "Only SELECT queries are allowed. Use insert_row, update_rows, or delete_rows for modifications."
        )
    # Reject dangerous statements embedded after SELECT
    for keyword in ("INSERT", "UPDATE", "DELETE", "DROP"):
        if keyword in stripped.split("SELECT", 1)[0]:
            raise ToolError(f"Query contains disallowed keyword: {keyword}")

    conn = get_connection()
    try:
        bind_params = params or []
        rows = conn.execute(sql, bind_params).fetchmany(1000)
        return [dict(row) for row in rows]
    except sqlite3.OperationalError as e:
        raise ToolError(f"Query error: {e}")
    finally:
        conn.close()


@mcp.tool
def update_rows(
    table_name: str, data: dict, where: str, params: list | None = None
) -> str:
    """Update rows in a table matching the WHERE clause.

    Params: table_name — target table, data — dict of columns to update,
    where — WHERE clause (required for safety), params — bind params for WHERE.
    """
    if not where or not where.strip():
        raise ToolError(
            "WHERE clause is required for safety. To update all rows, use 'WHERE 1=1'."
        )

    conn = get_connection()
    try:
        set_clause = ", ".join([f"{col} = ?" for col in data.keys()])
        set_values = list(data.values())
        bind_params = set_values + (params or [])

        cursor = conn.execute(
            f"UPDATE [{table_name}] SET {set_clause} WHERE {where}",
            bind_params,
        )
        conn.commit()
        return f"Updated {cursor.rowcount} rows in '{table_name}'"
    except sqlite3.OperationalError as e:
        raise ToolError(f"Update error: {e}")
    finally:
        conn.close()


@mcp.tool
def delete_rows(
    table_name: str, where: str, params: list | None = None
) -> str:
    """Delete rows from a table matching the WHERE clause.

    Params: table_name — target table, where — WHERE clause (required for safety),
    params — bind params for WHERE.
    """
    if not where or not where.strip():
        raise ToolError(
            "WHERE clause is required for safety. To delete all rows, use 'WHERE 1=1'."
        )

    conn = get_connection()
    try:
        bind_params = params or []
        cursor = conn.execute(
            f"DELETE FROM [{table_name}] WHERE {where}",
            bind_params,
        )
        conn.commit()
        return f"Deleted {cursor.rowcount} rows from '{table_name}'"
    except sqlite3.OperationalError as e:
        raise ToolError(f"Delete error: {e}")
    finally:
        conn.close()


# ── Resources ──


@mcp.resource("db://tables")
def resource_list_tables() -> str:
    """List all tables in the database as a JSON array."""
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        ).fetchall()
        return json.dumps([row["name"] for row in rows])
    finally:
        conn.close()


@mcp.resource("db://tables/{table_name}/schema")
def resource_table_schema(table_name: str) -> str:
    """Return the schema for a specific table as JSON."""
    conn = get_connection()
    try:
        rows = conn.execute(f"PRAGMA table_info([{table_name}])").fetchall()
        schema = [
            {
                "name": row["name"],
                "type": row["type"],
                "notnull": bool(row["notnull"]),
                "default_value": row["dflt_value"],
                "primary_key": bool(row["pk"]),
            }
            for row in rows
        ]
        return json.dumps(schema)
    finally:
        conn.close()


@mcp.resource("db://tables/{table_name}/count")
def resource_table_count(table_name: str) -> str:
    """Return the row count for a specific table."""
    conn = get_connection()
    try:
        result = conn.execute(f"SELECT COUNT(*) as cnt FROM [{table_name}]").fetchone()
        return json.dumps({"table": table_name, "count": result["cnt"]})
    finally:
        conn.close()


@mcp.resource("db://stats")
def resource_db_stats() -> str:
    """Return database statistics: file size, table count, total rows across all tables."""
    conn = get_connection()
    try:
        db_path = get_db_path()
        file_size = os.path.getsize(db_path) if os.path.exists(db_path) else 0

        tables = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        ).fetchall()
        table_count = len(tables)

        total_rows = 0
        for table in tables:
            count = conn.execute(
                f"SELECT COUNT(*) as cnt FROM [{table['name']}]"
            ).fetchone()
            total_rows += count["cnt"]

        return json.dumps({
            "file_size_bytes": file_size,
            "table_count": table_count,
            "total_rows": total_rows,
        })
    finally:
        conn.close()


# ── Main ──

if __name__ == "__main__":
    transport = os.environ.get("MCP_TRANSPORT", "http").lower()
    if transport == "stdio":
        mcp.run(transport="stdio")
    else:
        mcp.run(transport="http", port=8000)
