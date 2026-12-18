from pathlib import Path
import sqlite3
import sys


ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "daily_reports.sqlite3"


def columns(conn, table):
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def add_column_if_missing(conn, table, name, definition):
    if name not in columns(conn, table):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")


def apply(conn):
    add_column_if_missing(conn, "raw_reports", "resolution_status", "TEXT NOT NULL DEFAULT 'pending'")
    add_column_if_missing(conn, "raw_reports", "resolution_note", "TEXT NOT NULL DEFAULT ''")
    add_column_if_missing(conn, "raw_reports", "resolved_at", "TEXT NOT NULL DEFAULT ''")


def main(path=None):
    db_path = Path(path) if path else DB_PATH
    with sqlite3.connect(str(db_path)) as conn:
        apply(conn)
    print(f"migration applied: {db_path}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else None)
