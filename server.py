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


# ── Main ──

if __name__ == "__main__":
    transport = os.environ.get("MCP_TRANSPORT", "http").lower()
    if transport == "stdio":
        mcp.run(transport="stdio")
    else:
        mcp.run(transport="http", port=8000)
