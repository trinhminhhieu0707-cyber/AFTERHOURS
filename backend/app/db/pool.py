"""psycopg 3 connection pool management (raw SQL, no ORM) with pgvector text loader."""
from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

import psycopg
from psycopg.adapt import Loader
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool


class _PgVectorTextLoader(Loader):
    """Decode pgvector text format '[0.1,0.2,...]' natively into list[float]."""

    def load(self, data: bytes | bytearray | memoryview) -> list[float]:
        text = bytes(data).decode("ascii").strip()
        if text == "[]":
            return []
        return [float(x) for x in text[1:-1].split(",")]


def register_pgvector_loader(conn: psycopg.Connection) -> None:
    """Register pgvector decoder on a psycopg 3 connection if the `vector` type exists."""
    info = conn.adapters.types.get("vector")
    if info is None:
        with conn.cursor() as cur:
            cur.execute("SELECT oid FROM pg_type WHERE typname = 'vector' LIMIT 1")
            row = cur.fetchone()
        if row is None:
            return
        oid = row["oid"] if isinstance(row, dict) else row[0]
    else:
        oid = info.oid
    conn.adapters.register_loader(oid, _PgVectorTextLoader)


class Database:
    """Thin wrapper around psycopg_pool.ConnectionPool."""

    def __init__(self, dsn: str, min_size: int = 1, max_size: int = 10) -> None:
        self.dsn = dsn
        self._pool = ConnectionPool(
            conninfo=dsn,
            min_size=min_size,
            max_size=max_size,
            kwargs={"row_factory": dict_row},
            configure=self._configure_conn,
            open=False,
        )

    @staticmethod
    def _configure_conn(conn: psycopg.Connection) -> None:
        register_pgvector_loader(conn)
        conn.commit()

    def open(self) -> None:
        self._pool.open(wait=True)

    def close(self) -> None:
        self._pool.close()

    @contextmanager
    def connection(self, *, timeout: float | None = None) -> Iterator[psycopg.Connection]:
        kwargs = {"timeout": timeout} if timeout is not None else {}
        with self._pool.connection(**kwargs) as conn:
            yield conn

    @contextmanager
    def cursor(self) -> Iterator[psycopg.Cursor]:
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                yield cur
            conn.commit()
