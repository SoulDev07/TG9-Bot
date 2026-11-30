from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest

from services.selfroles import assignable_selfroles
from tests.helpers import FakeGuild, FakeRole, make_member
from tests.test_views import make_interaction
from views.selfroles import PersistentSelfRoleView, SelfRoleSelect, SelfRoleSelectView


def make_role(role_id: int, name: str = "Role", *, permissions: int = 0) -> FakeRole:
    role = FakeRole(role_id, role_id=role_id)
    role.name = f"{name}{role_id}"
    role.permissions = SimpleNamespace(value=permissions)
    return role


@pytest.fixture
def member():
    member = make_member(77, position=5)
    member.roles = []
    member.add_roles = AsyncMock()
    member.remove_roles = AsyncMock()
    return member


async def configure(bot, guild: FakeGuild, *roles: FakeRole) -> None:
    """Register ``roles`` as self-roles and make the guild able to resolve them."""
    by_id = {role.id: role for role in roles}
    guild.get_role = lambda role_id: by_id.get(role_id)
    for role in roles:
        await bot.guild_repo.add_role(guild.id, role.id, "selfrole")


def pick(select: SelfRoleSelect, *role_ids: int) -> None:
    select._values = [str(r) for r in role_ids]


async def test_select_adds_only_newly_selected_roles(member, guild: FakeGuild, bot):
    gamer, artist = make_role(10), make_role(11)
    await configure(bot, guild, gamer, artist)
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
    await configure(bot, guild, gamer)
    member.add_roles.side_effect = discord.Forbidden(MagicMock(status=403), "nope")
    select = SelfRoleSelect([gamer], member)
    pick(select, 10)
    interaction = make_interaction(member, guild, bot=bot)

    await select.callback(interaction)

    assert interaction.response.send_message.await_args.kwargs["embed"].title == "Permission Error"


async def test_select_refuses_a_role_that_became_dangerous_after_configuration(
    member, guild: FakeGuild, bot
):
    """An admin granting Manage Roles to a configured self-role must not leak it to members."""
    gamer = make_role(10)
    await configure(bot, guild, gamer)
    select = SelfRoleSelect([gamer], member)  # the menu was opened while the role was safe
    gamer.permissions = SimpleNamespace(value=discord.Permissions(manage_roles=True).value)
    pick(select, 10)
    interaction = make_interaction(member, guild, bot=bot)

    await select.callback(interaction)

    member.add_roles.assert_not_awaited()
    embed = interaction.response.send_message.await_args.kwargs["embed"]
    assert any(field.name == "No Longer Available" for field in embed.fields)


async def test_select_refuses_a_role_removed_from_the_configuration(member, guild: FakeGuild, bot):
    gamer = make_role(10)
    await configure(bot, guild, gamer)
    select = SelfRoleSelect([gamer], member)
    await bot.guild_repo.remove_role(guild.id, gamer.id, "selfrole")
    pick(select, 10)

    await select.callback(make_interaction(member, guild, bot=bot))

    member.add_roles.assert_not_awaited()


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


async def test_assignable_selfroles_filters_unsafe_roles(bot, guild: FakeGuild):
    safe = make_role(20)
    dangerous = make_role(21, permissions=discord.Permissions(ban_members=True).value)
    managed = make_role(22)
    managed.managed = True
    too_high = make_role(150)
    await configure(bot, guild, safe, dangerous, managed, too_high)

    assert await assignable_selfroles(bot, guild) == [safe]


async def test_open_picker_requires_a_guild_member(bot, guild: FakeGuild):
    interaction = make_interaction(MagicMock(spec=discord.User), None, bot=bot)
    await PersistentSelfRoleView().open_picker_button.callback(interaction)
    assert "server" in interaction.response.send_message.await_args.args[0]


async def test_open_picker_without_configured_roles(bot, guild: FakeGuild, member):
    interaction = make_interaction(member, guild, bot=bot)
    interaction.user = MagicMock(spec=discord.Member, id=member.id)

    await PersistentSelfRoleView().open_picker_button.callback(interaction)

    embed = interaction.response.send_message.await_args.kwargs["embed"]
    assert embed.title == "No Self-Roles Available"


async def test_open_picker_skips_roles_above_the_bot(bot, guild: FakeGuild, member):
    await configure(bot, guild, make_role(200))
    interaction = make_interaction(member, guild, bot=bot)
    interaction.user = MagicMock(spec=discord.Member, id=member.id)

    await PersistentSelfRoleView().open_picker_button.callback(interaction)

    embed = interaction.response.send_message.await_args.kwargs["embed"]
    assert embed.title == "No Self-Roles Available"


async def test_open_picker_shows_assignable_roles(bot, guild: FakeGuild, member):
    await configure(bot, guild, make_role(20))
    interaction = make_interaction(member, guild, bot=bot)
    real_member = make_member(member.id, position=5)
    real_member.roles = []
    interaction.user = real_member

    await PersistentSelfRoleView().open_picker_button.callback(interaction)

    kwargs = interaction.response.send_message.await_args.kwargs
    assert isinstance(kwargs["view"], SelfRoleSelectView)
    assert kwargs["ephemeral"] is True
