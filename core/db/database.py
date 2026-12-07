"""Asynchronous SQLite connection pool supporting concurrent readers and serialized writes."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any

import aiosqlite

from core.db.migrator import get_schema_version, run_migrations
from core.logger import get_logger

logger = get_logger()

_current_writer: ContextVar[aiosqlite.Connection | None] = ContextVar(
    "_current_writer", default=None
)
_current_reader: ContextVar[aiosqlite.Connection | None] = ContextVar(
    "_current_reader", default=None
)
_post_commit_hooks: ContextVar[list[Callable[[], Any]] | None] = ContextVar(
    "_post_commit_hooks", default=None
)


class DatabaseManager:
    """High-performance SQLite pool managing concurrent WAL readers and a serialized writer.

    Architecture:
        - Single Dedicated Writer: Serializes all mutations to prevent SQLITE_BUSY deadlocks.
        - Reader Pool: Concurrent reader connections executed via a bounded queue.
        - Deadlock-Free Task Borrowing: Coroutines nesting connection contexts reuse the held
          connection via contextvars, avoiding self-deadlocks and pool starvation.
        - Threading: Blocking directory creation offloaded to worker threads via asyncio.to_thread.
    """

    __slots__ = (
        "_closed",
        "_db_path",
        "_init_lock",
        "_reader_connections",
        "_reader_pool",
        "_reader_pool_size",
        "_timeout",
        "_writer_conn",
        "_writer_lock",
    )

    def __init__(
        self,
        db_path: str = "data/tg9.db",
        reader_pool_size: int = 5,
        timeout: float = 5.0,
    ) -> None:
        self._db_path = db_path
        self._reader_pool_size = reader_pool_size
        self._timeout = timeout

        self._writer_conn: aiosqlite.Connection | None = None
        self._writer_lock = asyncio.Lock()
        self._reader_pool: asyncio.Queue[aiosqlite.Connection] = asyncio.Queue(
            maxsize=reader_pool_size
        )
        self._reader_connections: list[aiosqlite.Connection] = []
        self._init_lock = asyncio.Lock()
        self._closed = False

    async def _create_connection(self) -> aiosqlite.Connection:
        """Create and tune an individual SQLite connection with optimal pragmas."""
        await asyncio.to_thread(Path(self._db_path).parent.mkdir, parents=True, exist_ok=True)
        conn = await aiosqlite.connect(self._db_path)
        conn.row_factory = aiosqlite.Row
        await conn.execute("PRAGMA foreign_keys = ON;")
        await conn.execute("PRAGMA journal_mode = WAL;")
        await conn.execute("PRAGMA synchronous = NORMAL;")
        await conn.execute("PRAGMA busy_timeout = 5000;")
        await conn.execute("PRAGMA temp_store = MEMORY;")
        await conn.execute("PRAGMA cache_size = -64000;")
        await conn.execute("PRAGMA mmap_size = 268435456;")
        return conn

    async def _ensure_initialized(self) -> aiosqlite.Connection:
        """Lazily open the writer connection and reader pool; returns the writer."""
        if self._writer_conn is not None:
            return self._writer_conn

        async with self._init_lock:
            if self._writer_conn is None:
                self._writer_conn = await self._create_connection()
                for _ in range(self._reader_pool_size):
                    reader = await self._create_connection()
                    self._reader_connections.append(reader)
                    await self._reader_pool.put(reader)
            return self._writer_conn

    async def _acquire_writer(self) -> aiosqlite.Connection:
        writer = await self._ensure_initialized()
        await asyncio.wait_for(self._writer_lock.acquire(), timeout=self._timeout)
        return writer

    async def _release_writer(self) -> None:
        if self._writer_lock.locked():
            self._writer_lock.release()

    @asynccontextmanager
    async def read(self) -> AsyncIterator[aiosqlite.Connection]:
        """Acquire a reader connection from the pool, supporting concurrent readers."""
        writer = _current_writer.get()
        if writer is not None:
            yield writer
            return

        reader = _current_reader.get()
        if reader is not None:
            yield reader
            return

        await self._ensure_initialized()
        conn = await asyncio.wait_for(self._reader_pool.get(), timeout=self._timeout)
        token = _current_reader.set(conn)
        try:
            yield conn
        finally:
            _current_reader.reset(token)
            await self._reader_pool.put(conn)

    @property
    def is_in_write_transaction(self) -> bool:
        """Whether the current coroutine is executing inside an active ``write()`` block."""
        return _current_writer.get() is not None

    def after_commit(self, callback: Callable[[], Any]) -> None:
        """Run ``callback`` once the enclosing ``write()`` commits, or immediately if outside one.

        If the enclosing transaction rolls back, queued callbacks are discarded so caches are
        never poisoned by rolled-back writes.
        """
        hooks = _post_commit_hooks.get()
        if hooks is not None:
            hooks.append(callback)
        else:
            callback()

    @asynccontextmanager
    async def write(self) -> AsyncIterator[aiosqlite.Connection]:
        """Run a block as one atomic transaction on the dedicated writer connection.

        The outermost ``write()`` commits when the block exits cleanly and rolls back when it
        raises. Nested ``write()`` calls (including those made by other repositories) join the
        enclosing transaction, so a service can wrap several repository calls in a single
        ``async with db.write():`` to make them all-or-nothing. Reads inside the block see its
        uncommitted changes and, because the writer lock is held, cannot race other writers.
        """
        writer = _current_writer.get()
        if writer is not None:
            yield writer
            return

        conn = await self._acquire_writer()
        token = _current_writer.set(conn)
        hooks: list[Callable[[], Any]] = []
        hooks_token = _post_commit_hooks.set(hooks)
        try:
            yield conn
            await conn.commit()
        except BaseException:
            hooks.clear()
            await conn.rollback()
            raise
        finally:
            _post_commit_hooks.reset(hooks_token)
            _current_writer.reset(token)
            await self._release_writer()

        for hook in hooks:
            hook()

    async def initialize(self) -> None:
        """Create database directory, apply tables and indexes, and verify WAL mode."""
        await self._ensure_initialized()
        async with self.write() as conn:
            applied = await run_migrations(conn, self._db_path)
            schema_version = await get_schema_version(conn)

        logger.info(
            "database_initialized",
            path=self._db_path,
            reader_pool_size=self._reader_pool_size,
            schema_version=schema_version,
            migrations_applied=applied,
        )

    async def close(self) -> None:
        """Gracefully drain the reader pool and close the persistent writer connection."""
        async with self._init_lock:
            if self._closed:
                return
            self._closed = True

            async with self._writer_lock:
                if self._writer_conn is not None:
                    with contextlib.suppress(Exception):
                        await self._writer_conn.execute("PRAGMA optimize;")
                    await self._writer_conn.close()
                    self._writer_conn = None

            for conn in self._reader_connections:
                await conn.close()
            self._reader_connections.clear()

            logger.info("database_closed", path=self._db_path)
