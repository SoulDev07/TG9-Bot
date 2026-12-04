"""Repository handling per-guild settings, modules, roles and data retention."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from aiocache import SimpleMemoryCache

from core.db.base import BaseRepository
from core.db.models import GuildSettings
from core.modules import MODULES

if TYPE_CHECKING:
    import discord

    from core.db.database import DatabaseManager

ROLE_TYPES = ("admin", "mod", "selfrole")

# Tables whose rows are owned by a single guild, deleted wholesale by ``delete_guild_data``.
# ``guild_settings`` is last; its ON DELETE CASCADE clears ``guild_modules`` and ``guild_roles``.
_GUILD_SCOPED_TABLES = (
    "mod_cases",
    "temp_bans",
    "warning_settings",
    "warning_reasons",
    "warning_actions",
    "warnings",
    "reminders",
    "guild_settings",
)


class GuildRepository(BaseRepository):
    """Repository handling per-guild settings, modules, and roles with aiocache."""

    __slots__ = ("_cache",)

    def __init__(self, db: DatabaseManager) -> None:
        super().__init__(db)
        self._cache = SimpleMemoryCache(ttl=300)

    async def get_prefix(self, guild_id: int, default: str = "!") -> str:
        """Fetch custom prefix from memory cache or database."""
        cache_key = f"prefix:{guild_id}"
        cached: str | None = await self._cache.get(cache_key)
        if cached is not None:
            return cached

        settings = await self.get(guild_id)
        prefix = settings.prefix if settings else default
        await self._cache.set(cache_key, prefix, ttl=600)
        return prefix

    async def get(self, guild_id: int) -> GuildSettings | None:
        """Fetch settings for a guild, or return None if unconfigured."""
        cache_key = f"guild_settings:{guild_id}"
        cached: GuildSettings | None = await self._cache.get(cache_key)
        if cached is not None:
            return cached

        async with self.db.read() as conn:
            cursor = await conn.execute(
                "SELECT * FROM guild_settings WHERE guild_id = ?",
                (guild_id,),
            )
            row = await cursor.fetchone()
        if not row:
            return None

        settings = GuildSettings.model_validate(dict(row))
        await self._cache.set(cache_key, settings, ttl=300)
        await self._cache.set(f"prefix:{guild_id}", settings.prefix, ttl=600)
        return settings

    async def get_or_create(self, guild_id: int, default_prefix: str = "!") -> GuildSettings:
        """Fetch guild settings, or provision default records if first time seen."""
        existing = await self.get(guild_id)
        if existing:
            return existing

        now_iso = datetime.now(UTC).isoformat()
        async with self.db.write() as conn:
            await conn.execute(
                """
                INSERT OR IGNORE INTO guild_settings (guild_id, prefix, created_at, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (guild_id, default_prefix, now_iso, now_iso),
            )
            for spec in MODULES.values():
                await conn.execute(
                    """
                    INSERT OR IGNORE INTO guild_modules (guild_id, module, enabled)
                    VALUES (?, ?, ?)
                    """,
                    (guild_id, spec.name, int(spec.default_enabled)),
                )

        created = await self.get(guild_id)
        assert created is not None
        return created

    async def _update_settings_column(self, guild_id: int, column: str, value: object) -> None:
        """Set one ``guild_settings`` column (internal; ``column`` is never user input)."""
        await self.get_or_create(guild_id)
        now_iso = datetime.now(UTC).isoformat()
        async with self.db.write() as conn:
            await conn.execute(
                f"UPDATE guild_settings SET {column} = ?, updated_at = ? WHERE guild_id = ?",
                (value, now_iso, guild_id),
            )
        await self._cache.delete(f"guild_settings:{guild_id}")

    async def update_prefix(self, guild_id: int, prefix: str) -> None:
        """Update the custom prefix for a guild."""
        await self._update_settings_column(guild_id, "prefix", prefix)
        await self._cache.set(f"prefix:{guild_id}", prefix, ttl=600)

    async def set_modlog_channel(self, guild_id: int, channel_id: int | None) -> None:
        """Set or clear the designated moderation audit log channel."""
        await self._update_settings_column(guild_id, "modlog_channel_id", channel_id)

    async def set_welcome_channel(self, guild_id: int, channel_id: int | None) -> None:
        """Set or clear the welcome announcements channel."""
        await self._update_settings_column(guild_id, "welcome_channel_id", channel_id)

    async def set_welcome_message(self, guild_id: int, message: str | None) -> None:
        """Set a custom welcome template, or clear it to restore the default."""
        await self._update_settings_column(guild_id, "welcome_message", message)

    async def is_module_enabled(self, guild_id: int, module: str) -> bool:
        """Check whether a specific feature module is enabled in a guild."""
        name = module.lower()
        cache_key = f"mod:{guild_id}:{name}"
        cached: bool | None = await self._cache.get(cache_key)
        if cached is not None:
            return cached

        spec = MODULES.get(name)
        default = spec.default_enabled if spec else True
        async with self.db.read() as conn:
            cursor = await conn.execute(
                "SELECT enabled FROM guild_modules WHERE guild_id = ? AND module = ?",
                (guild_id, name),
            )
            row = await cursor.fetchone()
        enabled = bool(row["enabled"]) if row is not None else default
        await self._cache.set(cache_key, enabled, ttl=300)
        return enabled

    async def get_module_states(self, guild_id: int) -> dict[str, bool]:
        """Fetch the enabled state of every registered module for a guild."""
        states: dict[str, bool] = {}
        all_cached = True
        for spec in MODULES.values():
            cached: bool | None = await self._cache.get(f"mod:{guild_id}:{spec.name}")
            if cached is None:
                all_cached = False
                break
            states[spec.name] = cached
        if all_cached:
            return states

        states = {spec.name: spec.default_enabled for spec in MODULES.values()}
        async with self.db.read() as conn:
            cursor = await conn.execute(
                "SELECT module, enabled FROM guild_modules WHERE guild_id = ?",
                (guild_id,),
            )
            for row in await cursor.fetchall():
                if row["module"] in states:
                    states[row["module"]] = bool(row["enabled"])
        for name, enabled in states.items():
            await self._cache.set(f"mod:{guild_id}:{name}", enabled, ttl=300)
        return states

    async def set_module_enabled(self, guild_id: int, module: str, enabled: bool) -> None:
        """Toggle an individual module on or off for a guild."""
        name = module.lower()
        if name not in MODULES:
            raise ValueError(f"Unknown module: {module}")
        await self.get_or_create(guild_id)
        async with self.db.write() as conn:
            await conn.execute(
                """
                INSERT INTO guild_modules (guild_id, module, enabled)
                VALUES (?, ?, ?)
                ON CONFLICT(guild_id, module) DO UPDATE SET enabled = excluded.enabled
                """,
                (guild_id, name, int(enabled)),
            )
        await self._cache.set(f"mod:{guild_id}:{name}", enabled, ttl=300)

    async def add_role(self, guild_id: int, role_id: int, role_type: str) -> None:
        """Assign an administrative, moderator or self-assignable role to a guild."""
        normalized_type = role_type.lower()
        await self.get_or_create(guild_id)

        async with self.db.write() as conn:
            await conn.execute(
                """
                INSERT OR IGNORE INTO guild_roles (guild_id, role_id, role_type)
                VALUES (?, ?, ?)
                """,
                (guild_id, role_id, normalized_type),
            )

        await self._cache.delete(f"roles:{guild_id}:{normalized_type}")

    async def remove_role(self, guild_id: int, role_id: int, role_type: str) -> bool:
        """Remove a configured role."""
        normalized_type = role_type.lower()
        async with self.db.write() as conn:
            cursor = await conn.execute(
                """
                DELETE FROM guild_roles
                WHERE guild_id = ? AND role_id = ? AND role_type = ?
                """,
                (guild_id, role_id, normalized_type),
            )
            removed = cursor.rowcount > 0

        if removed:
            await self._cache.delete(f"roles:{guild_id}:{normalized_type}")
        return removed

    async def get_roles(self, guild_id: int, role_type: str) -> set[int]:
        """Fetch all configured role IDs for a role type in a guild."""
        normalized_type = role_type.lower()
        cache_key = f"roles:{guild_id}:{normalized_type}"
        cached_roles = await self._cache.get(cache_key)
        if cached_roles is not None:
            return set(cached_roles)

        async with self.db.read() as conn:
            cursor = await conn.execute(
                "SELECT role_id FROM guild_roles WHERE guild_id = ? AND role_type = ?",
                (guild_id, normalized_type),
            )
            rows = await cursor.fetchall()
        role_ids = {row["role_id"] for row in rows}
        await self._cache.set(cache_key, role_ids, ttl=300)
        return set(role_ids)

    async def has_role_type(self, member: discord.Member, role_type: str) -> bool:
        """Check if a guild member has any configured role matching the role type."""
        configured_roles = await self.get_roles(member.guild.id, role_type)
        if not configured_roles:
            return False
        return any(role.id in configured_roles for role in member.roles)

    async def get_all_roles(self, guild_id: int) -> dict[str, set[int]]:
        """Fetch all configured roles grouped by type for a guild."""
        cached_result: dict[str, set[int]] = {}
        all_cached = True
        for rtype in ROLE_TYPES:
            cached_roles = await self._cache.get(f"roles:{guild_id}:{rtype}")
            if cached_roles is None:
                all_cached = False
                break
            cached_result[rtype] = set(cached_roles)
        if all_cached:
            return cached_result

        async with self.db.read() as conn:
            cursor = await conn.execute(
                "SELECT role_id, role_type FROM guild_roles WHERE guild_id = ?",
                (guild_id,),
            )
            rows = await cursor.fetchall()

        result: dict[str, set[int]] = {role_type: set() for role_type in ROLE_TYPES}
        for row in rows:
            result.setdefault(row["role_type"].lower(), set()).add(row["role_id"])

        for rtype, rids in result.items():
            await self._cache.set(f"roles:{guild_id}:{rtype}", set(rids), ttl=300)
        return result

    async def get_all_guild_ids(self) -> list[int]:
        """Return every guild that has stored settings."""
        async with self.db.read() as conn:
            cursor = await conn.execute("SELECT guild_id FROM guild_settings")
            return [row["guild_id"] for row in await cursor.fetchall()]

    async def mark_left(self, guild_id: int, when: datetime | None = None) -> None:
        """Record that the bot left a guild (first departure time wins)."""
        stamp = (when or datetime.now(UTC)).isoformat()
        async with self.db.write() as conn:
            await conn.execute(
                "UPDATE guild_settings SET left_at = COALESCE(left_at, ?) WHERE guild_id = ?",
                (stamp, guild_id),
            )
        await self._cache.delete(f"guild_settings:{guild_id}")

    async def mark_rejoined(self, guild_id: int) -> None:
        """Clear the departure marker when the bot is (back) in a guild."""
        async with self.db.write() as conn:
            await conn.execute(
                "UPDATE guild_settings SET left_at = NULL WHERE guild_id = ? AND left_at IS NOT NULL",
                (guild_id,),
            )
        await self._cache.delete(f"guild_settings:{guild_id}")

    async def reconcile_departures(
        self, is_present: Callable[[int], bool], when: datetime | None = None
    ) -> tuple[int, int]:
        """Batch-reconcile guild departure/rejoin markers in a single transaction."""
        async with self.db.read() as conn:
            cursor = await conn.execute("SELECT guild_id, left_at FROM guild_settings")
            rows = await cursor.fetchall()

        stamp = (when or datetime.now(UTC)).isoformat()
        to_mark_left: list[tuple[str, int]] = []
        to_mark_rejoined: list[tuple[int]] = []
        dirty_guilds: list[int] = []

        for row in rows:
            gid = row["guild_id"]
            present = is_present(gid)
            is_left = row["left_at"] is not None
            if not present and not is_left:
                to_mark_left.append((stamp, gid))
                dirty_guilds.append(gid)
            elif present and is_left:
                to_mark_rejoined.append((gid,))
                dirty_guilds.append(gid)

        if not dirty_guilds:
            return 0, 0

        async with self.db.write() as conn:
            if to_mark_left:
                await conn.executemany(
                    "UPDATE guild_settings SET left_at = COALESCE(left_at, ?) WHERE guild_id = ?",
                    to_mark_left,
                )
            if to_mark_rejoined:
                await conn.executemany(
                    "UPDATE guild_settings SET left_at = NULL"
                    " WHERE guild_id = ? AND left_at IS NOT NULL",
                    to_mark_rejoined,
                )

        for gid in dirty_guilds:
            await self._cache.delete(f"guild_settings:{gid}")

        return len(to_mark_left), len(to_mark_rejoined)

    async def get_guilds_left_before(self, cutoff: datetime) -> list[int]:
        """Return guilds the bot left before ``cutoff`` (due for data deletion)."""
        async with self.db.read() as conn:
            cursor = await conn.execute(
                "SELECT guild_id FROM guild_settings WHERE left_at IS NOT NULL AND left_at <= ?",
                (cutoff.isoformat(),),
            )
            return [row["guild_id"] for row in await cursor.fetchall()]

    async def delete_guild_data(self, guild_id: int) -> None:
        """Permanently delete every row this bot stores for a guild, in one transaction."""
        async with self.db.write() as conn:
            for table in _GUILD_SCOPED_TABLES:
                await conn.execute(f"DELETE FROM {table} WHERE guild_id = ?", (guild_id,))

        await self._cache.delete(f"guild_settings:{guild_id}")
        await self._cache.delete(f"prefix:{guild_id}")
        for name in MODULES:
            await self._cache.delete(f"mod:{guild_id}:{name}")
        for role_type in ROLE_TYPES:
            await self._cache.delete(f"roles:{guild_id}:{role_type}")
