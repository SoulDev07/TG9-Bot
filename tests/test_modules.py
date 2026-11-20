"""Tests for the module registry, module gating and command visibility defaults."""

from __future__ import annotations

import importlib
import inspect
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import discord
import pytest
from discord.ext import commands

from core.exceptions import ModuleDisabled
from core.modules import MODULES, ModuleCog, ensure_module_enabled
from tests.helpers import make_member

COGS_DIR = Path(__file__).resolve().parent.parent / "cogs"


def _load_cog_classes() -> list[type[commands.Cog]]:
    classes: list[type[commands.Cog]] = []
    for path in sorted(COGS_DIR.glob("*.py")):
        if path.name.startswith("__"):
            continue
        module = importlib.import_module(f"cogs.{path.stem}")
        classes.extend(
            cls
            for _, cls in inspect.getmembers(module, inspect.isclass)
            if issubclass(cls, commands.Cog) and cls.__module__ == module.__name__
        )
    return classes


COG_CLASSES = _load_cog_classes()


class TestRegistry:
    def test_registry_is_consistent(self) -> None:
        assert MODULES, "at least one module must be registered"
        for name, spec in MODULES.items():
            assert spec.name == name == name.lower()
            assert spec.label and spec.description and spec.emoji

    def test_buttons_fit_discord_component_limits(self) -> None:
        # Settings dashboard: 4 per row plus a refresh button must stay within 5 rows x 5.
        assert len(MODULES) <= 20

    @pytest.mark.parametrize("cog_cls", COG_CLASSES, ids=lambda c: c.__name__)
    def test_every_module_cog_declares_a_registered_module(self, cog_cls) -> None:
        if issubclass(cog_cls, ModuleCog):
            assert cog_cls.module_name in MODULES

    def test_every_registered_module_is_used_by_a_cog(self) -> None:
        used = {c.module_name for c in COG_CLASSES if issubclass(c, ModuleCog)}
        assert used == set(MODULES)


class TestGating:
    @staticmethod
    def _ctx(bot, guild, author):
        return SimpleNamespace(bot=bot, guild=guild, author=author)

    async def test_enabled_by_default(self, bot, guild, moderator) -> None:
        assert await ensure_module_enabled(self._ctx(bot, guild, moderator), "fun")

    async def test_disabled_module_blocks_regular_members(self, bot, guild, moderator) -> None:
        await bot.guild_repo.set_module_enabled(guild.id, "fun", False)
        moderator.guild_permissions = SimpleNamespace(administrator=False)
        with pytest.raises(ModuleDisabled):
            await ensure_module_enabled(self._ctx(bot, guild, moderator), "fun")

    async def test_administrators_bypass_so_they_cannot_lock_themselves_out(
        self, bot, guild, moderator
    ) -> None:
        await bot.guild_repo.set_module_enabled(guild.id, "fun", False)
        moderator.guild_permissions = SimpleNamespace(administrator=True)
        assert await ensure_module_enabled(self._ctx(bot, guild, moderator), "fun")

    async def test_bot_owner_bypasses(self, bot, guild, moderator) -> None:
        await bot.guild_repo.set_module_enabled(guild.id, "fun", False)
        moderator.guild_permissions = SimpleNamespace(administrator=False)
        bot.config.owners.add(moderator.id)
        assert await ensure_module_enabled(self._ctx(bot, guild, moderator), "fun")

    async def test_direct_messages_are_never_gated(self, bot) -> None:
        ctx = SimpleNamespace(bot=bot, guild=None, author=SimpleNamespace(id=1))
        assert await ensure_module_enabled(ctx, "fun")

    async def test_toggles_are_per_guild(self, bot, guild) -> None:
        await bot.guild_repo.set_module_enabled(guild.id, "fun", False)
        assert await bot.guild_repo.is_module_enabled(guild.id, "fun") is False
        assert await bot.guild_repo.is_module_enabled(guild.id + 1, "fun") is True

    async def test_cog_check_uses_the_cogs_module(self, bot, guild, moderator) -> None:
        from cogs.fun import Fun

        await bot.guild_repo.set_module_enabled(guild.id, "fun", False)
        moderator.guild_permissions = SimpleNamespace(administrator=False)
        with pytest.raises(ModuleDisabled) as exc_info:
            await Fun(bot).cog_check(self._ctx(bot, guild, moderator))  # type: ignore[arg-type]
        assert exc_info.value.module_name == "fun"


class TestModuleRepository:
    async def test_new_guilds_get_every_registered_module_seeded(self, bot, guild) -> None:
        await bot.guild_repo.get_or_create(guild.id)
        states = await bot.guild_repo.get_module_states(guild.id)
        assert set(states) == set(MODULES)
        assert all(states.values())

    async def test_unknown_modules_cannot_be_toggled(self, bot, guild) -> None:
        with pytest.raises(ValueError, match="Unknown module"):
            await bot.guild_repo.set_module_enabled(guild.id, "teleportation", True)

    async def test_toggle_persists_across_cache_expiry(self, bot, guild) -> None:
        await bot.guild_repo.set_module_enabled(guild.id, "welcome", False)
        await bot.guild_repo._cache.clear()
        assert (await bot.guild_repo.get_module_states(guild.id))["welcome"] is False


# Commands intentionally usable by every member.
PUBLIC_COMMANDS = {"selfroles"}
STAFF_COGS = {"Moderation", "Warnings", "Cases", "Cleanup", "Builder", "Setup", "Data", "Welcome"}


class TestCommandVisibility:
    @pytest.mark.parametrize(
        "cog_cls",
        [c for c in COG_CLASSES if c.__name__ in STAFF_COGS],
        ids=lambda c: c.__name__,
    )
    def test_staff_commands_are_hidden_from_regular_members(self, cog_cls) -> None:
        cog = cog_cls(MagicMock())
        top_level = [c for c in cog.get_commands() if c.name not in PUBLIC_COMMANDS]
        assert top_level, f"{cog_cls.__name__} exposes no staff commands"
        for command in top_level:
            app_command = command.app_command
            assert app_command is not None, command.name
            assert app_command.default_permissions is not None, (
                f"/{command.name} is visible to every member; add default_permissions"
            )

    def test_recurring_reminders_are_staff_only_but_personal_ones_are_not(self) -> None:
        from cogs.reminders import Reminders

        commands_by_name = {c.name: c for c in Reminders(MagicMock()).get_commands()}
        assert commands_by_name["remindrepeat"].app_command.default_permissions is not None
        assert commands_by_name["remindme"].app_command.default_permissions is None

    def test_destructive_commands_require_the_matching_discord_permission(self) -> None:
        from cogs.moderation import Moderation

        by_name = {c.name: c for c in Moderation(MagicMock()).get_commands()}
        expected = {
            "ban": discord.Permissions(ban_members=True),
            "kick": discord.Permissions(kick_members=True),
            "timeout": discord.Permissions(moderate_members=True),
            "massban": discord.Permissions(administrator=True),
        }
        for name, permissions in expected.items():
            assert by_name[name].app_command.default_permissions == permissions, name

    def test_ban_commands_check_the_bots_own_permissions_up_front(self) -> None:
        from cogs.moderation import Moderation

        by_name = {c.name: c for c in Moderation(make_member(1)).get_commands()}
        # bot_has_permissions adds a check beyond guild_only + the privilege check.
        for name in ("ban", "kick", "timeout", "softban", "tempban", "massban"):
            assert len(by_name[name].checks) >= 3, name
