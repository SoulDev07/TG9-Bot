"""Tests for privilege resolution, permission checks and role hierarchy rules."""

from __future__ import annotations

from types import SimpleNamespace

import discord
import pytest

from core.checks import PrivilegeLevel, admin_or_permissions, mod_or_permissions
from core.exceptions import HierarchyError, MissingRoleOrPermission
from core.hierarchy import validate_hierarchy
from tests.helpers import BOT_ID, GUILD_OWNER_ID, FakeRole, make_member

ADMIN_ROLE_ID = 7001
MOD_ROLE_ID = 7002


def _author(guild, user_id: int = 40, *, role_ids=(), **perms):
    member = make_member(user_id, position=20, roles=[FakeRole(1, rid) for rid in role_ids])
    member.guild = guild
    member.guild_permissions = discord.Permissions(**perms)
    return member


def _context(bot, guild, author):
    return SimpleNamespace(bot=bot, guild=guild, author=author)


class TestPrivilegeLevel:
    async def test_bot_owner_outranks_everything(self, bot, guild) -> None:
        bot.config.owners.add(99)
        ctx = _context(bot, guild, _author(guild, 99))
        assert await PrivilegeLevel.from_ctx(ctx) is PrivilegeLevel.BOT_OWNER

    async def test_guild_owner(self, bot, guild) -> None:
        ctx = _context(bot, guild, _author(guild, GUILD_OWNER_ID))
        assert await PrivilegeLevel.from_ctx(ctx) is PrivilegeLevel.GUILD_OWNER

    async def test_discord_administrator_is_admin(self, bot, guild) -> None:
        ctx = _context(bot, guild, _author(guild, administrator=True))
        assert await PrivilegeLevel.from_ctx(ctx) is PrivilegeLevel.ADMIN

    async def test_configured_admin_role_is_admin(self, bot, guild) -> None:
        await bot.guild_repo.add_role(guild.id, ADMIN_ROLE_ID, "admin")
        ctx = _context(bot, guild, _author(guild, role_ids=[ADMIN_ROLE_ID]))
        assert await PrivilegeLevel.from_ctx(ctx) is PrivilegeLevel.ADMIN

    async def test_manage_guild_is_mod(self, bot, guild) -> None:
        ctx = _context(bot, guild, _author(guild, manage_guild=True))
        assert await PrivilegeLevel.from_ctx(ctx) is PrivilegeLevel.MOD

    async def test_configured_mod_role_is_mod(self, bot, guild) -> None:
        await bot.guild_repo.add_role(guild.id, MOD_ROLE_ID, "mod")
        ctx = _context(bot, guild, _author(guild, role_ids=[MOD_ROLE_ID]))
        assert await PrivilegeLevel.from_ctx(ctx) is PrivilegeLevel.MOD

    async def test_roles_of_another_guild_config_grant_nothing(self, bot, guild) -> None:
        await bot.guild_repo.add_role(guild.id + 1, MOD_ROLE_ID, "mod")
        ctx = _context(bot, guild, _author(guild, role_ids=[MOD_ROLE_ID]))
        assert await PrivilegeLevel.from_ctx(ctx) is PrivilegeLevel.NONE

    async def test_regular_member_has_no_privilege(self, bot, guild) -> None:
        ctx = _context(bot, guild, _author(guild))
        assert await PrivilegeLevel.from_ctx(ctx) is PrivilegeLevel.NONE

    async def test_dm_context_has_no_privilege(self, bot) -> None:
        ctx = SimpleNamespace(bot=bot, guild=None, author=SimpleNamespace(id=5))
        assert await PrivilegeLevel.from_ctx(ctx) is PrivilegeLevel.NONE


class TestCheckDecorators:
    @staticmethod
    def _predicate(decorator):
        async def command(ctx): ...

        return decorator(command).__commands_checks__[0]

    async def test_mod_check_accepts_mod_role_and_rejects_strangers(self, bot, guild) -> None:
        await bot.guild_repo.add_role(guild.id, MOD_ROLE_ID, "mod")
        check = self._predicate(mod_or_permissions(kick_members=True))

        assert await check(_context(bot, guild, _author(guild, role_ids=[MOD_ROLE_ID])))
        with pytest.raises(MissingRoleOrPermission):
            await check(_context(bot, guild, _author(guild)))

    async def test_mod_check_accepts_matching_discord_permission(self, bot, guild) -> None:
        check = self._predicate(mod_or_permissions(kick_members=True))
        assert await check(_context(bot, guild, _author(guild, kick_members=True)))

    async def test_admin_check_rejects_mod_only(self, bot, guild) -> None:
        await bot.guild_repo.add_role(guild.id, MOD_ROLE_ID, "mod")
        check = self._predicate(admin_or_permissions(administrator=True))
        with pytest.raises(MissingRoleOrPermission):
            await check(_context(bot, guild, _author(guild, role_ids=[MOD_ROLE_ID])))


class TestHierarchy:
    def _ctx(self, bot, guild, author_position: int):
        author = guild.add_member(make_member(40, position=author_position))
        return SimpleNamespace(bot=bot, guild=guild, author=author)

    def test_higher_role_may_moderate_lower(self, bot, guild) -> None:
        ctx = self._ctx(bot, guild, 50)
        target = guild.add_member(make_member(41, position=10))
        validate_hierarchy(ctx.bot, ctx.guild, ctx.author, target)

    @pytest.mark.parametrize("target_position", [50, 60])
    def test_equal_or_higher_target_is_refused(self, bot, guild, target_position) -> None:
        ctx = self._ctx(bot, guild, 50)
        target = guild.add_member(make_member(41, position=target_position))
        with pytest.raises(HierarchyError, match="Your highest role"):
            validate_hierarchy(ctx.bot, ctx.guild, ctx.author, target)

    def test_target_above_the_bot_is_refused(self, bot, guild) -> None:
        guild.owner_id = 999
        ctx = self._ctx(bot, guild, 200)
        target = guild.add_member(make_member(41, position=100))
        with pytest.raises(HierarchyError, match="My highest role"):
            validate_hierarchy(ctx.bot, ctx.guild, ctx.author, target)

    def test_server_owner_and_self_and_bot_are_protected(self, bot, guild) -> None:
        ctx = self._ctx(bot, guild, 50)
        owner = guild.add_member(make_member(GUILD_OWNER_ID, position=1))
        with pytest.raises(HierarchyError, match="server owner"):
            validate_hierarchy(ctx.bot, ctx.guild, ctx.author, owner)
        with pytest.raises(HierarchyError, match="yourself"):
            validate_hierarchy(ctx.bot, ctx.guild, ctx.author, ctx.author)
        with pytest.raises(HierarchyError, match="myself"):
            validate_hierarchy(ctx.bot, ctx.guild, ctx.author, guild.me)
        assert guild.me.id == BOT_ID

    def test_guild_owner_may_moderate_regardless_of_rank(self, bot, guild) -> None:
        owner = guild.add_member(make_member(GUILD_OWNER_ID, position=1))
        ctx = SimpleNamespace(bot=bot, guild=guild, author=owner)
        target = guild.add_member(make_member(41, position=90))
        validate_hierarchy(ctx.bot, ctx.guild, ctx.author, target)
