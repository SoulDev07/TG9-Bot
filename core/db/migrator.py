"""Versioned SQL migrations driven by ``PRAGMA user_version``.

Migration files live in ``core/db/migrations`` and are named ``NNNN_description.sql`` with
gap-free numbering starting at 0001. Each runs inside one transaction together with the version
bump, and a consistent backup is taken first whenever an existing database is about to change.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import aiosqlite

from core.logger import get_logger

logger = get_logger()

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
_FILENAME = re.compile(r"^(?P<version>\d{4})_(?P<name>[a-z0-9_]+)\.sql$")


@dataclass(frozen=True, slots=True)
class Migration:
    """A single versioned schema change."""

    version: int
    name: str
    sql: str


def load_migrations(directory: Path = MIGRATIONS_DIR) -> list[Migration]:
    """Read and validate every migration file in ``directory`` (blocking disk I/O)."""
    migrations: list[Migration] = []
    for path in sorted(directory.glob("*.sql")):
        match = _FILENAME.match(path.name)
        if match is None:
            raise ValueError(f"Invalid migration filename: {path.name}")
        migrations.append(
            Migration(
                version=int(match["version"]),
                name=match["name"],
                sql=path.read_text(encoding="utf-8"),
            )
        )

    for expected, migration in enumerate(migrations, start=1):
        if migration.version != expected:
            raise ValueError(
                f"Migration numbering must be gap-free: expected {expected:04d}, "
                f"found {migration.version:04d}_{migration.name}"
            )
    return migrations


async def get_schema_version(conn: aiosqlite.Connection) -> int:
    """Return the schema version stored in the database header."""
    cursor = await conn.execute("PRAGMA user_version;")
    row = await cursor.fetchone()
    return int(row[0]) if row else 0


async def _has_user_tables(conn: aiosqlite.Connection) -> bool:
    cursor = await conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' LIMIT 1;"
    )
    return await cursor.fetchone() is not None


async def backup_database(conn: aiosqlite.Connection, db_path: str, version: int) -> Path:
    """Write a consistent snapshot of the database next to it (``<dir>/backups``)."""
    path = Path(db_path)
    backup_dir = path.parent / "backups"
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    target = backup_dir / f"{path.stem}-pre-v{version}-{stamp}.db"
    await asyncio.to_thread(backup_dir.mkdir, parents=True, exist_ok=True)
    await conn.execute("VACUUM INTO ?;", (str(target),))
    return target


async def run_migrations(
    conn: aiosqlite.Connection,
    db_path: str,
    *,
    target: int | None = None,
    backup: bool = True,
    migrations: list[Migration] | None = None,
) -> list[int]:
    """Apply every pending migration up to ``target`` and return the versions applied."""
    if migrations is None:
        migrations = await asyncio.to_thread(load_migrations)
    latest = migrations[-1].version if migrations else 0
    goal = latest if target is None else min(target, latest)

    current = await get_schema_version(conn)
    if current > latest:
        raise RuntimeError(
            f"Database schema v{current} is newer than this bot supports (v{latest}). "
            "Upgrade the bot or restore a matching backup."
        )

    pending = [m for m in migrations if current < m.version <= goal]
    if not pending:
        return []

    if backup and db_path != ":memory:" and (current > 0 or await _has_user_tables(conn)):
        backup_path = await backup_database(conn, db_path, current)
        logger.info("database_backup_created", path=str(backup_path), schema_version=current)

    applied: list[int] = []
    for migration in pending:
        script = f"BEGIN IMMEDIATE;\n{migration.sql}\nPRAGMA user_version = {migration.version};\nCOMMIT;"
        try:
            await conn.executescript(script)
        except BaseException:
            with contextlib.suppress(Exception):
                await conn.execute("ROLLBACK;")
            raise
        applied.append(migration.version)
        logger.info("database_migrated", version=migration.version, name=migration.name)

    return applied
