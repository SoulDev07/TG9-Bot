"""Tests for the versioned SQL migration runner."""

from __future__ import annotations

from pathlib import Path

import aiosqlite
import pytest

from core.db.database import DatabaseManager
from core.db.migrator import Migration, get_schema_version, load_migrations, run_migrations

CREATE_TABLE = Migration(
    1, "create_table", "CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT);"
)
ADD_COLUMN = Migration(2, "add_column", "ALTER TABLE items ADD COLUMN extra TEXT;")
BROKEN = Migration(
    2,
    "broken",
    "CREATE TABLE half_done (id INTEGER); ALTER TABLE missing_table ADD COLUMN x TEXT;",
)


async def _columns(conn: aiosqlite.Connection, table: str) -> list[str]:
    rows = await (await conn.execute(f"PRAGMA table_info({table})")).fetchall()
    return [row[1] for row in rows]


def test_shipped_migrations_are_valid_and_gap_free() -> None:
    migrations = load_migrations()
    assert [m.version for m in migrations] == list(range(1, len(migrations) + 1))
    assert all(m.sql.strip() for m in migrations)


def test_gap_in_numbering_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "0001_a.sql").write_text("SELECT 1;")
    (tmp_path / "0003_c.sql").write_text("SELECT 1;")
    with pytest.raises(ValueError, match="gap-free"):
        load_migrations(tmp_path)


def test_bad_filename_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "init.sql").write_text("SELECT 1;")
    with pytest.raises(ValueError, match="Invalid migration filename"):
        load_migrations(tmp_path)


async def test_fresh_database_reaches_latest_version(db: DatabaseManager) -> None:
    async with db.read() as conn:
        assert await get_schema_version(conn) == load_migrations()[-1].version


async def test_baseline_schema_covers_welcome_and_retention_settings(db: DatabaseManager) -> None:
    async with db.read() as conn:
        columns = await _columns(conn, "guild_settings")
    assert {"welcome_channel_id", "welcome_message", "left_at"} <= set(columns)


async def test_upgrade_applies_only_pending_migrations_and_keeps_data(tmp_path: Path) -> None:
    path = tmp_path / "app.db"
    async with aiosqlite.connect(path) as conn:
        assert await run_migrations(conn, str(path), migrations=[CREATE_TABLE]) == [1]
        await conn.execute("INSERT INTO items (name) VALUES ('kept')")
        await conn.commit()

    async with aiosqlite.connect(path) as conn:
        assert await run_migrations(conn, str(path), migrations=[CREATE_TABLE, ADD_COLUMN]) == [2]
        assert await get_schema_version(conn) == 2
        assert "extra" in await _columns(conn, "items")
        row = await (await conn.execute("SELECT name, extra FROM items")).fetchone()
        assert row is not None
        assert tuple(row) == ("kept", None)

        assert await run_migrations(conn, str(path), migrations=[CREATE_TABLE, ADD_COLUMN]) == []


async def test_backup_is_written_before_upgrading_an_existing_database(tmp_path: Path) -> None:
    path = tmp_path / "live.db"
    async with aiosqlite.connect(path) as conn:
        await run_migrations(conn, str(path), migrations=[CREATE_TABLE])
        await conn.execute("INSERT INTO items (name) VALUES ('before')")
        await conn.commit()

    async with aiosqlite.connect(path) as conn:
        await run_migrations(conn, str(path), migrations=[CREATE_TABLE, ADD_COLUMN])

    backups = list((tmp_path / "backups").glob("live-pre-v1-*.db"))
    assert len(backups) == 1
    async with aiosqlite.connect(backups[0]) as backup:
        assert await get_schema_version(backup) == 1
        assert "extra" not in await _columns(backup, "items")
        row = await (await backup.execute("SELECT name FROM items")).fetchone()
        assert row is not None
        assert row[0] == "before"


async def test_fresh_database_is_not_backed_up(tmp_path: Path) -> None:
    manager = DatabaseManager(db_path=str(tmp_path / "new.db"), reader_pool_size=1)
    await manager.initialize()
    await manager.close()
    assert not (tmp_path / "backups").exists()


async def test_failed_migration_rolls_back_completely(tmp_path: Path) -> None:
    path = tmp_path / "x.db"
    async with aiosqlite.connect(path) as conn:
        await run_migrations(conn, str(path), migrations=[CREATE_TABLE])

        with pytest.raises(aiosqlite.OperationalError):
            await run_migrations(conn, str(path), migrations=[CREATE_TABLE, BROKEN])

        assert await get_schema_version(conn) == 1
        leftover = await (
            await conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'half_done'")
        ).fetchone()
        assert leftover is None


async def test_database_newer_than_the_bot_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "future.db"
    async with aiosqlite.connect(path) as conn:
        await conn.execute("PRAGMA user_version = 999")
        with pytest.raises(RuntimeError, match="newer than this bot supports"):
            await run_migrations(conn, str(path))
