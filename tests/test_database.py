"""Integration tests for DatabaseManager SQLite connection pool and WAL concurrency."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from core.db.database import DatabaseManager


@pytest.fixture
async def db_manager(tmp_path: Path):
    """Fixture providing a temporary, fully initialized DatabaseManager."""
    db_file = tmp_path / "test.db"
    manager = DatabaseManager(db_path=str(db_file), reader_pool_size=4)
    await manager.initialize()
    yield manager
    await manager.close()


@pytest.mark.asyncio
async def test_database_initialization(db_manager: DatabaseManager) -> None:
    """Verify that the database initializes and sets WAL journal mode."""
    async with db_manager.read() as conn:
        cursor = await conn.execute("PRAGMA journal_mode;")
        row = await cursor.fetchone()
        assert row is not None
        assert row[0].lower() == "wal"


@pytest.mark.asyncio
async def test_concurrent_readers(db_manager: DatabaseManager) -> None:
    """Verify that multiple concurrent readers execute in parallel without blocking."""

    async def reader_task(reader_id: int) -> int:
        async with db_manager.read() as conn:
            cursor = await conn.execute("SELECT ? AS val;", (reader_id,))
            row = await cursor.fetchone()
            assert row is not None
            return row["val"]

    results = await asyncio.gather(*(reader_task(i) for i in range(10)))
    assert results == list(range(10))


@pytest.mark.asyncio
async def test_serialized_writer_transactions(db_manager: DatabaseManager) -> None:
    """Verify that writer mutations execute cleanly and commit data."""
    async with db_manager.write() as conn:
        await conn.execute(
            """
            INSERT INTO blacklist (user_id, reason, created_at, created_by)
            VALUES (?, ?, ?, ?)
            """,
            (1001, "Test blacklisted user", "2026-10-26T00:00:00Z", 9999),
        )
        await conn.commit()

    async with db_manager.read() as conn:
        cursor = await conn.execute("SELECT reason FROM blacklist WHERE user_id = 1001;")
        row = await cursor.fetchone()
        assert row is not None
        assert row["reason"] == "Test blacklisted user"


@pytest.mark.asyncio
async def test_task_local_reentrant_borrowing(db_manager: DatabaseManager) -> None:
    """Verify that nested connection contexts in the same task borrow without deadlocking."""
    async with db_manager.write() as outer_conn:  # noqa: SIM117
        async with db_manager.write() as inner_conn:
            assert outer_conn is inner_conn
            async with db_manager.read() as read_conn:
                assert read_conn is outer_conn
                cursor = await read_conn.execute("SELECT 42 AS num;")
                row = await cursor.fetchone()
                assert row is not None
                assert row["num"] == 42


@pytest.mark.asyncio
async def test_database_schema_check_constraints(db_manager: DatabaseManager) -> None:
    """Verify check constraints and default timestamps across tables."""
    import aiosqlite

    async with db_manager.write() as conn:
        await conn.execute("INSERT INTO guild_settings (guild_id) VALUES (12345);")
        await conn.commit()

        with pytest.raises(aiosqlite.IntegrityError):
            await conn.execute(
                "INSERT INTO guild_modules (guild_id, module, enabled) VALUES (12345, 'fun', 5);"
            )

        with pytest.raises(aiosqlite.IntegrityError):
            await conn.execute(
                "INSERT INTO guild_roles (guild_id, role_id, role_type) VALUES (12345, 99, 'invalid_role');"
            )

        with pytest.raises(aiosqlite.IntegrityError):
            await conn.execute(
                "INSERT INTO warning_actions (guild_id, points, action) VALUES (12345, 3, 'explode');"
            )

        with pytest.raises(aiosqlite.IntegrityError):
            await conn.execute(
                "INSERT INTO reminders (user_id, message, remind_at, repeat_interval_seconds) VALUES (1, 'hi', '2026-01-01', 10);"
            )

        cursor = await conn.execute(
            "SELECT created_at, updated_at FROM guild_settings WHERE guild_id = 12345;"
        )
        row = await cursor.fetchone()
        assert row is not None
        assert row["created_at"] is not None
        assert row["updated_at"] is not None


@pytest.mark.asyncio
async def test_outermost_write_commits_and_failure_rolls_back(
    db_manager: DatabaseManager,
) -> None:
    """Verify that outermost write commits and errors trigger a rollback."""
    async with db_manager.write() as conn:
        await conn.execute("INSERT INTO bot_statuses (text) VALUES ('kept')")

    with pytest.raises(RuntimeError):
        async with db_manager.write() as conn:
            await conn.execute("INSERT INTO bot_statuses (text) VALUES ('lost')")
            raise RuntimeError("boom")

    async with db_manager.read() as conn:
        rows = await (await conn.execute("SELECT text FROM bot_statuses")).fetchall()
    assert [row["text"] for row in rows] == ["kept"]


@pytest.mark.asyncio
async def test_nested_write_joins_the_outer_transaction(
    db_manager: DatabaseManager,
) -> None:
    """Verify nested write contexts join the outer transaction and roll back together."""
    with pytest.raises(RuntimeError):
        async with db_manager.write():
            async with db_manager.write() as inner:
                await inner.execute("INSERT INTO bot_statuses (text) VALUES ('nested')")
            raise RuntimeError("outer fails after inner succeeded")

    async with db_manager.read() as conn:
        assert await (await conn.execute("SELECT 1 FROM bot_statuses")).fetchone() is None

