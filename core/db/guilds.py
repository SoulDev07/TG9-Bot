"""Repository handling per-guild settings, modules, roles and data retention."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from core.auditlog import AUDITLOG_EVENTS
from core.cache import MISSING, BoundedTTLCache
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
        self._cache: BoundedTTLCache[str, Any] = BoundedTTLCache(maxsize=10_000, ttl=300)

    async def get_prefix(self, guild_id: int, default: str = "!") -> str:
        """Fetch custom prefix from memory cache or database."""
        cache_key = f"prefix:{guild_id}"
        if not self.db.is_in_write_transaction:
            cached = self._cache.get_sync(cache_key)
            if cached is not MISSING:
                return str(cached)

        async def _load() -> str:
            settings = await self.get(guild_id)
            return settings.prefix if settings else default

        return str(
            await self._cache.get_or_load(
                cache_key,
                _load,
                ttl=600,
                bypass_cache=self.db.is_in_write_transaction,
            )
        )

    async def get(self, guild_id: int) -> GuildSettings | None:
        """Fetch settings for a guild, or return None if unconfigured."""
        cache_key = f"guild_settings:{guild_id}"
        bypass = self.db.is_in_write_transaction
        if not bypass:
            cached = self._cache.get_sync(cache_key)
            if cached is not MISSING:
                return cached  # type: ignore[no-any-return]

        async def _load() -> GuildSettings | None:
            async with self.db.read() as conn:
                cursor = await conn.execute(
                    "SELECT * FROM guild_settings WHERE guild_id = ?",
                    (guild_id,),
                )
                row = await cursor.fetchone()
            if not row:
                return None
            settings = GuildSettings.model_validate(dict(row))
            if not bypass:
                self._cache.set_sync(f"prefix:{guild_id}", settings.prefix, ttl=600)
            return settings

        return await self._cache.get_or_load(
            cache_key,
            _load,
            ttl=300,
            bypass_cache=bypass,
        )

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
            self.db.after_commit(lambda: self._cache.delete_sync(f"guild_settings:{guild_id}"))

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
            self.db.after_commit(lambda: self._cache.delete_sync(f"guild_settings:{guild_id}"))

    async def update_prefix(self, guild_id: int, prefix: str) -> None:
        """Update the custom prefix for a guild."""
        async with self.db.write():
            await self._update_settings_column(guild_id, "prefix", prefix)
            self.db.after_commit(
                lambda: self._cache.set_sync(f"prefix:{guild_id}", prefix, ttl=600)
            )

    async def set_modlog_channel(self, guild_id: int, channel_id: int | None) -> None:
        """Set or clear the designated moderation audit log channel."""
        await self._update_settings_column(guild_id, "modlog_channel_id", channel_id)

    async def set_auditlog_channel(self, guild_id: int, channel_id: int | None) -> None:
        """Set or clear the passive event audit log channel."""
        await self._update_settings_column(guild_id, "auditlog_channel_id", channel_id)

    async def get_auditlog_events(self, guild_id: int) -> dict[str, bool]:
        """Return enabled/disabled state for every registered audit log event."""
        cache_key = f"auditlog_events:{guild_id}"
        bypass = self.db.is_in_write_transaction
        if not bypass:
            cached = self._cache.get_sync(cache_key)
            if cached is not MISSING:
                return cached  # type: ignore[no-any-return]

        async def _load() -> dict[str, bool]:
            async with self.db.read() as conn:
                cursor = await conn.execute(
                    "SELECT event_key, enabled FROM guild_auditlog_events WHERE guild_id = ?",
                    (guild_id,),
                )
                rows = await cursor.fetchall()
            states = {key: spec.default_enabled for key, spec in AUDITLOG_EVENTS.items()}
            for row in rows:
                key = row["event_key"]
                if key in states:
                    states[key] = bool(row["enabled"])
            return states

        return await self._cache.get_or_load(cache_key, _load, ttl=300, bypass_cache=bypass)

    async def is_auditlog_event_enabled(self, guild_id: int, event_key: str) -> bool:
        """Check whether a specific passive audit log event is enabled in a guild."""
        spec = AUDITLOG_EVENTS.get(event_key)
        if spec is None:
            return False
        states = await self.get_auditlog_events(guild_id)
        return states.get(event_key, spec.default_enabled)

    async def set_auditlog_event(self, guild_id: int, event_key: str, enabled: bool) -> None:
        """Enable or disable a single passive audit log event for a guild."""
        if event_key not in AUDITLOG_EVENTS:
            raise ValueError(f"Unknown audit log event: {event_key}")
        await self.get_or_create(guild_id)
        async with self.db.write() as conn:
            await conn.execute(
                """
                INSERT INTO guild_auditlog_events (guild_id, event_key, enabled)
                VALUES (?, ?, ?)
                ON CONFLICT(guild_id, event_key) DO UPDATE SET enabled = excluded.enabled
                """,
                (guild_id, event_key, int(enabled)),
            )
            self.db.after_commit(lambda: self._cache.delete_sync(f"auditlog_events:{guild_id}"))

    async def set_all_auditlog_events(self, guild_id: int, states: dict[str, bool]) -> None:
        """Bulk-set passive audit log event toggles for a guild."""
        valid = [
            (guild_id, key, int(bool(val))) for key, val in states.items() if key in AUDITLOG_EVENTS
        ]
        if not valid:
            return
        await self.get_or_create(guild_id)
        async with self.db.write() as conn:
            await conn.executemany(
                """
                INSERT INTO guild_auditlog_events (guild_id, event_key, enabled)
                VALUES (?, ?, ?)
                ON CONFLICT(guild_id, event_key) DO UPDATE SET enabled = excluded.enabled
                """,
                valid,
            )
            self.db.after_commit(lambda: self._cache.delete_sync(f"auditlog_events:{guild_id}"))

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
        bypass = self.db.is_in_write_transaction
        if not bypass:
            cached = self._cache.get_sync(cache_key)
            if cached is not MISSING:
                return bool(cached)

        spec = MODULES.get(name)
        default = spec.default_enabled if spec else True

        async def _load() -> bool:
            async with self.db.read() as conn:
                cursor = await conn.execute(
                    "SELECT enabled FROM guild_modules WHERE guild_id = ? AND module = ?",
                    (guild_id, name),
                )
                row = await cursor.fetchone()
            return bool(row["enabled"]) if row is not None else default

        return bool(await self._cache.get_or_load(cache_key, _load, ttl=300, bypass_cache=bypass))

    async def get_module_states(self, guild_id: int) -> dict[str, bool]:
        """Fetch the enabled state of every registered module for a guild."""
        bypass = self.db.is_in_write_transaction
        if not bypass:
            states: dict[str, bool] = {}
            all_cached = True
            for spec in MODULES.values():
                cached = self._cache.get_sync(f"mod:{guild_id}:{spec.name}")
                if cached is MISSING:
                    all_cached = False
                    break
                states[spec.name] = bool(cached)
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
        if not bypass:
            for name, enabled in states.items():
                self._cache.set_sync(f"mod:{guild_id}:{name}", enabled, ttl=300)
        return states

    async def set_module_enabled(self, guild_id: int, module: str, enabled: bool) -> None:
        """Toggle an individual module on or off for a guild."""
        name = module.lower()
        if name not in MODULES:
            raise ValueError(f"Unknown module: {module}")
        async with self.db.write() as conn:
            await self.get_or_create(guild_id)
            await conn.execute(
                """
                INSERT INTO guild_modules (guild_id, module, enabled)
                VALUES (?, ?, ?)
                ON CONFLICT(guild_id, module) DO UPDATE SET enabled = excluded.enabled
                """,
                (guild_id, name, int(enabled)),
            )
            self.db.after_commit(
                lambda: self._cache.set_sync(f"mod:{guild_id}:{name}", enabled, ttl=300)
            )

    async def add_role(self, guild_id: int, role_id: int, role_type: str) -> None:
        """Assign an administrative, moderator or self-assignable role to a guild."""
        normalized_type = role_type.lower()
        async with self.db.write() as conn:
            await self.get_or_create(guild_id)
            await conn.execute(
                """
                INSERT OR IGNORE INTO guild_roles (guild_id, role_id, role_type)
                VALUES (?, ?, ?)
                """,
                (guild_id, role_id, normalized_type),
            )
            self.db.after_commit(
                lambda: self._cache.delete_sync(f"roles:{guild_id}:{normalized_type}")
            )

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
                self.db.after_commit(
                    lambda: self._cache.delete_sync(f"roles:{guild_id}:{normalized_type}")
                )
        return removed

    async def _get_roles_frozen(self, guild_id: int, role_type: str) -> frozenset[int]:
        normalized_type = role_type.lower()
        cache_key = f"roles:{guild_id}:{normalized_type}"
        bypass = self.db.is_in_write_transaction
        if not bypass:
            cached = self._cache.get_sync(cache_key)
            if cached is not MISSING:
                return cached  # type: ignore[no-any-return]

        async def _load() -> frozenset[int]:
            async with self.db.read() as conn:
                cursor = await conn.execute(
                    "SELECT role_id FROM guild_roles WHERE guild_id = ? AND role_type = ?",
                    (guild_id, normalized_type),
                )
                rows = await cursor.fetchall()
            return frozenset(row["role_id"] for row in rows)

        return await self._cache.get_or_load(cache_key, _load, ttl=300, bypass_cache=bypass)

    async def get_roles(self, guild_id: int, role_type: str) -> set[int]:
        """Fetch all configured role IDs for a role type in a guild."""
        return set(await self._get_roles_frozen(guild_id, role_type))

    async def has_role_type(self, member: discord.Member, role_type: str) -> bool:
        """Check if a guild member has any configured role matching the role type."""
        configured_roles = await self._get_roles_frozen(member.guild.id, role_type)
        if not configured_roles:
            return False
        return any(role.id in configured_roles for role in member.roles)

    async def get_all_roles(self, guild_id: int) -> dict[str, set[int]]:
        """Fetch all configured roles grouped by type for a guild."""
        bypass = self.db.is_in_write_transaction
        if not bypass:
            cached_result: dict[str, set[int]] = {}
            all_cached = True
            for rtype in ROLE_TYPES:
                cached_roles = self._cache.get_sync(f"roles:{guild_id}:{rtype}")
                if cached_roles is MISSING:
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

        if not bypass:
            for rtype, rids in result.items():
                self._cache.set_sync(f"roles:{guild_id}:{rtype}", frozenset(rids), ttl=300)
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
            self.db.after_commit(lambda: self._cache.delete_sync(f"guild_settings:{guild_id}"))

    async def mark_rejoined(self, guild_id: int) -> None:
        """Clear the departure marker when the bot is (back) in a guild."""
        async with self.db.write() as conn:
            await conn.execute(
                "UPDATE guild_settings SET left_at = NULL WHERE guild_id = ? AND left_at IS NOT NULL",
                (guild_id,),
            )
            self.db.after_commit(lambda: self._cache.delete_sync(f"guild_settings:{guild_id}"))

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

        def _invalidate_dirty() -> None:
            for gid in dirty_guilds:
                self._cache.delete_sync(f"guild_settings:{gid}")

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
            self.db.after_commit(_invalidate_dirty)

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

        def _invalidate() -> None:
            self._cache.delete_sync(f"guild_settings:{guild_id}")
            self._cache.delete_sync(f"prefix:{guild_id}")
            self._cache.delete_sync(f"auditlog_events:{guild_id}")
            for name in MODULES:
                self._cache.delete_sync(f"mod:{guild_id}:{name}")
            for role_type in ROLE_TYPES:
                self._cache.delete_sync(f"roles:{guild_id}:{role_type}")

        async with self.db.write() as conn:
            for table in _GUILD_SCOPED_TABLES:
                await conn.execute(f"DELETE FROM {table} WHERE guild_id = ?", (guild_id,))
            self.db.after_commit(_invalidate)
