from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from tests.helpers import FakeGuild, FakeRole, make_member
from tests.test_views import make_interaction
from views.selfroles import PersistentSelfRoleView, SelfRoleSelect, SelfRoleSelectView


def make_role(role_id: int, name: str = "Role") -> FakeRole:
    role = FakeRole(role_id, role_id=role_id)
    role.name = f"{name}{role_id}"
    return role


@pytest.fixture
def member():
    member = make_member(77, position=5)
    member.roles = []
    member.add_roles = AsyncMock()
    member.remove_roles = AsyncMock()
    return member


def pick(select: SelfRoleSelect, *role_ids: int) -> None:
    select._values = [str(r) for r in role_ids]


async def test_select_adds_only_newly_selected_roles(member, guild: FakeGuild, bot):
    gamer, artist = make_role(10), make_role(11)
    member.roles = [gamer]
    select = SelfRoleSelect([gamer, artist], member)
    pick(select, 10, 11)
    interaction = make_interaction(member, guild, bot=bot)

    await select.callback(interaction)

    member.add_roles.assert_awaited_once()
    assert member.add_roles.await_args.args == (artist,)
    member.remove_roles.assert_not_awaited()
    assert interaction.response.send_message.await_args.kwargs["embed"].title == "Roles Updated"


async def test_select_removes_deselected_roles(member, guild: FakeGuild, bot):
    gamer = make_role(10)
    member.roles = [gamer]
    select = SelfRoleSelect([gamer], member)
    pick(select)

    await select.callback(make_interaction(member, guild, bot=bot))

    member.remove_roles.assert_awaited_once()
    assert member.remove_roles.await_args.args == (gamer,)
    member.add_roles.assert_not_awaited()


async def test_select_reports_no_changes(member, guild: FakeGuild, bot):
    gamer = make_role(10)
    member.roles = [gamer]
    select = SelfRoleSelect([gamer], member)
    pick(select, 10)
    interaction = make_interaction(member, guild, bot=bot)

    await select.callback(interaction)

    assert interaction.response.send_message.await_args.kwargs["embed"].title == "No Changes"
    member.add_roles.assert_not_awaited()
    member.remove_roles.assert_not_awaited()


async def test_select_reports_missing_permissions(member, guild: FakeGuild, bot):
    gamer = make_role(10)
    member.add_roles.side_effect = discord.Forbidden(MagicMock(status=403), "nope")
    select = SelfRoleSelect([gamer], member)
    pick(select, 10)
    interaction = make_interaction(member, guild, bot=bot)

    await select.callback(interaction)

    assert interaction.response.send_message.await_args.kwargs["embed"].title == "Permission Error"


async def test_select_rejects_non_members(member, guild: FakeGuild, bot):
    select = SelfRoleSelect([make_role(10)], member)
    interaction = make_interaction(MagicMock(spec=discord.User), guild, bot=bot)

    await select.callback(interaction)

    assert "server" in interaction.response.send_message.await_args.args[0]


async def test_picker_view_paginates_roles_in_chunks_of_25(member):
    roles = [make_role(i) for i in range(1, 61)]
    view = SelfRoleSelectView(roles, member)
    assert [len(item.options) for item in view.children] == [25, 25, 10]
    assert "1-25" in view.children[0].placeholder


async def test_picker_view_only_serves_its_member(member, guild: FakeGuild, bot):
    view = SelfRoleSelectView([make_role(10)], member)
    stranger = make_interaction(make_member(999), guild, bot=bot)

    assert await view.interaction_check(stranger) is False
    assert await view.interaction_check(make_interaction(member, guild, bot=bot)) is True


async def test_open_picker_requires_a_guild_member(bot, guild: FakeGuild):
    interaction = make_interaction(MagicMock(spec=discord.User), None, bot=bot)
    await PersistentSelfRoleView(bot).open_picker_button.callback(interaction)
    assert "server" in interaction.response.send_message.await_args.args[0]


async def test_open_picker_without_configured_roles(bot, guild: FakeGuild, member):
    interaction = make_interaction(member, guild, bot=bot)
    interaction.user = MagicMock(spec=discord.Member, id=member.id)

    await PersistentSelfRoleView(bot).open_picker_button.callback(interaction)

    embed = interaction.response.send_message.await_args.kwargs["embed"]
    assert embed.title == "No Self-Roles Configured"


async def test_open_picker_skips_roles_above_the_bot(bot, guild: FakeGuild, member):
    high = make_role(200)
    guild.get_role = MagicMock(return_value=high)
    guild.me.top_role = make_role(50)
    await bot.guild_repo.add_role(guild.id, 200, "selfrole")
    interaction = make_interaction(member, guild, bot=bot)
    interaction.user = MagicMock(spec=discord.Member, id=member.id)

    await PersistentSelfRoleView(bot).open_picker_button.callback(interaction)

    embed = interaction.response.send_message.await_args.kwargs["embed"]
    assert embed.title == "No Assignable Roles"


async def test_open_picker_shows_assignable_roles(bot, guild: FakeGuild, member):
    low = make_role(20)
    guild.get_role = MagicMock(return_value=low)
    guild.me.top_role = make_role(50)
    await bot.guild_repo.add_role(guild.id, 20, "selfrole")
    interaction = make_interaction(member, guild, bot=bot)
    real_member = make_member(member.id, position=5)
    real_member.roles = []
    interaction.user = real_member

    await PersistentSelfRoleView(bot).open_picker_button.callback(interaction)

    kwargs = interaction.response.send_message.await_args.kwargs
    assert isinstance(kwargs["view"], SelfRoleSelectView)
    assert kwargs["ephemeral"] is True
