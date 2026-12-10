"""Sequential SQL migration runner.

Executes database/*.sql files in lexicographical order without rewriting schemas.
Tracks applied files in schema_migrations so repeated runs are idempotent.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import psycopg

from app.config import get_settings

CREATE_MIGRATIONS_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    filename   text PRIMARY KEY,
    applied_at timestamptz NOT NULL DEFAULT now()
);
"""

_HAS_BEGIN_RE = re.compile(r"^\s*(?:--[^\n]*\n|\s)*BEGIN\s*;", re.IGNORECASE)


def list_migration_files(migrations_dir: Path) -> list[Path]:
    return sorted(migrations_dir.glob("*.sql"), key=lambda p: p.name)


def run_migrations(database_url: str, migrations_dir: Path | None = None) -> list[str]:
    """Apply all unapplied *.sql files in order. Returns newly applied filenames."""
    if migrations_dir is None:
        migrations_dir = get_settings().database_migrations_dir

    files = list_migration_files(migrations_dir)
    applied_now: list[str] = []

    with psycopg.connect(database_url, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(CREATE_MIGRATIONS_TABLE_SQL)
            cur.execute("SELECT filename FROM schema_migrations")
            already_applied = {row[0] for row in cur.fetchall()}

            for sql_file in files:
                if sql_file.name in already_applied:
                    continue
                sql = sql_file.read_text(encoding="utf-8")
                if _HAS_BEGIN_RE.match(sql):
                    # File manages its own BEGIN...COMMIT transaction (e.g., 001_init.sql).
                    cur.execute(sql)
                    cur.execute(
                        "INSERT INTO schema_migrations (filename) VALUES (%(filename)s)",
                        {"filename": sql_file.name},
                    )
                else:
                    # Wrap standalone DDL files + tracking insert in a single transaction.
                    cur.execute("BEGIN")
                    try:
                        cur.execute(sql)
                        cur.execute(
                            "INSERT INTO schema_migrations (filename) VALUES (%(filename)s)",
                            {"filename": sql_file.name},
                        )
                    except Exception:
                        cur.execute("ROLLBACK")
                        raise
                    else:
                        cur.execute("COMMIT")
                applied_now.append(sql_file.name)

    return applied_now


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run AFTERHOURS SQL migrations in order.")
    parser.add_argument(
        "--database-url",
        default=None,
        help="PostgreSQL connection URL (defaults to DATABASE_URL env var).",
    )
    parser.add_argument(
        "--migrations-dir",
        default=None,
        help="Directory containing ordered *.sql migration files.",
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    dsn = args.database_url or settings.database_url
    m_dir = Path(args.migrations_dir) if args.migrations_dir else settings.database_migrations_dir

    applied = run_migrations(dsn, m_dir)
    if applied:
        print("Applied migrations:", ", ".join(applied))
    else:
        print("Database is up to date (no new migrations).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

