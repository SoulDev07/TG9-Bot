"""Comprehensive tests for interactive UI views."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import discord

from core.db.models import GuildSettings, ModCase, WarningRecord
from tests.helpers import (
    GUILD_ID,
    MODERATOR_ID,
    FakeGuild,
    FakeRole,
    make_member,
)
from views.builder import EmbedBuilderView
from views.cases import CaseHistoryPaginationView
from views.confirm import ConfirmView
from views.games import RockPaperScissorsView
from views.help import HelpCategorySelect, HelpMenuView
from views.pagination import BasePaginationView
from views.poll import PollView, _render_bar
from views.selfroles import PersistentSelfRoleView, SelfRoleSelect
from views.settings import ModuleToggleButton, RefreshButton, SettingsDashboardView
from views.setup import SetupWizardView
from views.warnings import WarningHistoryPaginationView


def make_interaction(
    user: MagicMock, guild: FakeGuild | None = None, bot: MagicMock | None = None
) -> MagicMock:
    interaction = MagicMock(spec=discord.Interaction)
    interaction.user = user
    interaction.guild = guild
    interaction.client = bot
    interaction.channel = guild.channels.get(555) if guild and hasattr(guild, "channels") else None
    interaction.response = AsyncMock()
    interaction.response.send_message = AsyncMock()
    interaction.response.edit_message = AsyncMock()
    interaction.response.send_modal = AsyncMock()
    interaction.response.defer = AsyncMock()
    interaction.followup = AsyncMock()
    interaction.followup.send = AsyncMock()
    return interaction


class TestConfirmView:
    async def test_confirm_button_success(self) -> None:
        user = make_member(MODERATOR_ID)
        view = ConfirmView(invoker_id=user.id)
        interaction = make_interaction(user)

        await view.confirm_button.callback(interaction)

        assert view.value is True
        assert view.confirm_button.disabled is True
        assert view.cancel_button.disabled is True
        interaction.response.edit_message.assert_awaited_once_with(view=view)

    async def test_cancel_button_success(self) -> None:
        user = make_member(MODERATOR_ID)
        view = ConfirmView(invoker_id=user.id)
        interaction = make_interaction(user)

        await view.cancel_button.callback(interaction)

        assert view.value is False
        assert view.confirm_button.disabled is True
        assert view.cancel_button.disabled is True
        interaction.response.edit_message.assert_awaited_once_with(view=view)

    async def test_unauthorized_user_blocked(self) -> None:
        user = make_member(MODERATOR_ID)
        intruder = make_member(999)
        view = ConfirmView(invoker_id=user.id)
        interaction = make_interaction(intruder)

        allowed = await view.interaction_check(interaction)
        assert allowed is False
        interaction.response.send_message.assert_awaited_once()

    async def test_on_timeout(self) -> None:
        view = ConfirmView(invoker_id=MODERATOR_ID)
        await view.on_timeout()
        assert view.value is False
        assert view.confirm_button.disabled is True
        assert view.cancel_button.disabled is True


class DummyPagination(BasePaginationView[int]):
    def build_embed(self) -> discord.Embed:
        items = self.get_current_page_items()
        return discord.Embed(title=f"Page {self.current_page + 1}", description=str(items))


class TestPaginationViews:
    async def test_base_pagination_navigation(self) -> None:
        items = list(range(12))
        user = make_member(MODERATOR_ID)
        view = DummyPagination(items=items, invoker_id=user.id, page_size=5)
        interaction = make_interaction(user)

        assert view.total_pages == 3
        assert view.current_page == 0
        assert view.prev_button.disabled is True
        assert view.next_button.disabled is False
        assert view.get_current_page_items() == [0, 1, 2, 3, 4]

        await view.next_button.callback(interaction)
        assert view.current_page == 1
        assert view.prev_button.disabled is False
        assert view.next_button.disabled is False

        await view.next_button.callback(interaction)
        assert view.current_page == 2
        assert view.prev_button.disabled is False
        assert view.next_button.disabled is True

        await view.prev_button.callback(interaction)
        assert view.current_page == 1

        await view.page_counter.callback(interaction)

    async def test_pagination_unauthorized(self) -> None:
        user = make_member(MODERATOR_ID)
        intruder = make_member(999)
        view = DummyPagination(items=[1, 2], invoker_id=user.id)
        interaction = make_interaction(intruder)

        assert await view.interaction_check(interaction) is False
        interaction.response.send_message.assert_awaited_once()

    async def test_pagination_on_timeout(self) -> None:
        view = DummyPagination(items=[1, 2], invoker_id=MODERATOR_ID)
        mock_msg = AsyncMock(spec=discord.Message)
        view.message = mock_msg
        await view.on_timeout()
        assert view.prev_button.disabled is True
        assert view.next_button.disabled is True
        mock_msg.edit.assert_awaited_once_with(view=view)

    def test_case_pagination_embed(self) -> None:
        cases = [
            ModCase(
                id=1,
                guild_id=GUILD_ID,
                case_number=1,
                action="ban",
                user_id=123,
                moderator_id=MODERATOR_ID,
                reason="Spamming",
            ),
        ]
        target = make_member(123)
        view = CaseHistoryPaginationView(cases=cases, target_user=target, invoker_id=MODERATOR_ID)
        assert view.cases == cases
        embed = view.build_embed()
        assert "Moderation History" in embed.title
        assert "Case #1 | BAN" in embed.description

    def test_case_pagination_empty(self) -> None:
        target = make_member(123)
        view = CaseHistoryPaginationView(cases=[], target_user=target, invoker_id=MODERATOR_ID)
        embed = view.build_embed()
        assert "No moderation cases recorded" in embed.description

    def test_warning_pagination_embed(self) -> None:
        warnings = [
            WarningRecord(
                id=1,
                guild_id=GUILD_ID,
                user_id=123,
                moderator_id=MODERATOR_ID,
                reason="Rule 1",
                points=2,
                case_number=1,
            ),
        ]
        target = make_member(123)
        view = WarningHistoryPaginationView(
            warnings=warnings, target_user=target, active_points=2, invoker_id=MODERATOR_ID
        )
        assert view.warnings == warnings
        embed = view.build_embed()
        assert "Warning Infractions" in embed.title
        assert "Warning ID #1" in embed.description
        assert "Active Warning Points" in embed.description

    def test_warning_pagination_empty(self) -> None:
        target = make_member(123)
        view = WarningHistoryPaginationView(
            warnings=[], target_user=target, active_points=0, invoker_id=MODERATOR_ID
        )
        embed = view.build_embed()
        assert "No warning records found" in embed.description


class TestGameViews:
    async def test_rps_choices(self) -> None:
        user = make_member(MODERATOR_ID)
        interaction = make_interaction(user)

        view = RockPaperScissorsView(invoker=user)
        await view.rock_button.callback(interaction)
        interaction.response.edit_message.assert_awaited_once()

    async def test_rps_intruder(self) -> None:
        user = make_member(MODERATOR_ID)
        intruder = make_member(999)
        view = RockPaperScissorsView(invoker=user)
        interaction = make_interaction(intruder)
        assert await view.interaction_check(interaction) is False

    async def test_rps_timeout(self) -> None:
        user = make_member(MODERATOR_ID)
        view = RockPaperScissorsView(invoker=user)
        mock_msg = AsyncMock(spec=discord.Message)
        view.message = mock_msg
        await view.on_timeout()
        mock_msg.edit.assert_awaited_once()


class TestPollView:
    def test_render_bar(self) -> None:
        assert _render_bar(0.0) == "░░░░░░░░░░"
        assert _render_bar(1.0) == "██████████"

    async def test_poll_voting(self, guild: FakeGuild) -> None:
        creator = make_member(MODERATOR_ID)
        view = PollView(question="Is test helpful?", creator=creator)

        voter = make_member(101)
        inter = make_interaction(voter, guild)

        await view.yes_button.callback(inter)
        assert view.votes[101] == "yes"

        await view.no_button.callback(inter)
        assert view.votes[101] == "no"

        await view.abstain_button.callback(inter)
        assert view.votes[101] == "abstain"

        # End poll
        await view.end_button.callback(make_interaction(creator, guild))
        assert view.yes_button.disabled is True


class TestSettingsDashboardView:
    async def test_settings_dashboard_flow(self, bot: MagicMock, guild: FakeGuild) -> None:
        admin = make_member(MODERATOR_ID)
        view = SettingsDashboardView(bot=bot, guild=guild, invoker_id=admin.id)

        await view.initialize()
        assert len(view.children) > 0

        # Build embed
        embed = await view.build_embed()
        assert "Server Settings Dashboard" in embed.title

        # Toggle module
        inter = make_interaction(admin, guild)
        await view.toggle_module(inter, "fun")
        inter.response.edit_message.assert_awaited_once()

        # Refresh
        inter_refresh = make_interaction(admin, guild)
        await view.refresh(inter_refresh)
        inter_refresh.response.edit_message.assert_awaited_once()

        # Unauthorized check
        intruder = make_member(999)
        inter_unauth = make_interaction(intruder, guild)
        assert await view.interaction_check(inter_unauth) is False

        # Button callbacks
        toggle_btn = next(c for c in view.children if isinstance(c, ModuleToggleButton))
        await toggle_btn.callback(inter)

        refresh_btn = next(c for c in view.children if isinstance(c, RefreshButton))
        await refresh_btn.callback(inter)


class TestSetupWizardView:
    async def test_setup_wizard_flow(self, bot: MagicMock, guild: FakeGuild) -> None:
        guild.get_role = MagicMock(return_value=None)
        settings = GuildSettings(guild_id=guild.id)
        admin = make_member(MODERATOR_ID)
        view = SetupWizardView(
            bot=bot,
            guild=guild,
            invoker_id=admin.id,
            initial_settings=settings,
            initial_admin_roles=set(),
            initial_mod_roles=set(),
        )

        embed = view.build_embed()
        assert "Server Setup Wizard" in embed.title

        # Interaction check
        inter_admin = make_interaction(admin, guild)
        assert await view.interaction_check(inter_admin) is True

        inter_intruder = make_interaction(make_member(999), guild)
        assert await view.interaction_check(inter_intruder) is False

        # Channel selections
        channel_selects = [c for c in view.children if isinstance(c, discord.ui.ChannelSelect)]
        if channel_selects:
            channel_selects[0]._values = [MagicMock(id=111)]
            await channel_selects[0].callback(inter_admin)
            assert view.selected_modlog_id == 111

            if len(channel_selects) > 1:
                channel_selects[1]._values = [MagicMock(id=222)]
                await channel_selects[1].callback(inter_admin)
                assert view.selected_welcome_id == 222

        # Role selections
        role_selects = [c for c in view.children if isinstance(c, discord.ui.RoleSelect)]
        if role_selects:
            role_selects[0]._values = [MagicMock(id=333)]
            await role_selects[0].callback(inter_admin)
            assert view.selected_admin_role_id == 333

        # Save button
        await view.save_button.callback(inter_admin)
        inter_admin.response.edit_message.assert_awaited()

        # Cancel button
        view2 = SetupWizardView(
            bot=bot,
            guild=guild,
            invoker_id=admin.id,
            initial_settings=settings,
            initial_admin_roles=set(),
            initial_mod_roles=set(),
        )
        await view2.cancel_button.callback(inter_admin)
        inter_admin.response.edit_message.assert_awaited()

        # Timeout
        await view2.on_timeout()


class TestSelfRolesViews:
    async def test_selfroles_flow(self, bot: MagicMock, guild: FakeGuild) -> None:
        role1 = FakeRole(10, role_id=10)
        role1.name = "Gamer"
        role1.managed = False

        member = make_member(MODERATOR_ID, position=5)
        member.roles = []
        member.add_roles = AsyncMock()
        member.remove_roles = AsyncMock()

        parent_view = discord.ui.View()
        select = SelfRoleSelect(roles=[role1], member=member)
        select._values = ["10"]
        parent_view.add_item(select)

        inter = make_interaction(member, guild, bot=bot)
        await select.callback(inter)
        member.add_roles.assert_awaited_once()

        # PersistentSelfRoleView
        view = PersistentSelfRoleView()
        inter.guild.get_role = MagicMock(return_value=role1)
        inter.guild.me.top_role = MagicMock(position=100)
        await bot.guild_repo.add_role(guild.id, 10, "selfrole")
        await view.open_picker_button.callback(inter)


class TestHelpMenuView:
    async def test_help_menu(self, bot: MagicMock) -> None:
        bot.user.name = "Tg9"
        bot.user.display_avatar = MagicMock(url="http://avatar")
        view = HelpMenuView(bot=bot, invoker_id=MODERATOR_ID)
        home_embed = view.build_home_embed()
        assert "Tg9 Command Directory" in home_embed.title

        # Select callback
        inter = make_interaction(make_member(MODERATOR_ID))
        select = next(c for c in view.children if isinstance(c, HelpCategorySelect))
        select._values = ["general"]
        await select.callback(inter)
        inter.response.edit_message.assert_awaited_once()

        # Select home
        select._values = ["home"]
        await select.callback(inter)

        # Timeout
        await view.on_timeout()


class TestEmbedBuilderView:
    async def test_builder_flow(self, bot: MagicMock, guild: FakeGuild) -> None:
        view = EmbedBuilderView(invoker_id=MODERATOR_ID)

        assert view.current_embed.title == "Embed Title"

        admin = make_member(MODERATOR_ID)
        inter = make_interaction(admin, guild)

        # Modal triggers
        await view.edit_content.callback(inter)
        inter.response.send_modal.assert_awaited()

        await view.add_field.callback(inter)
        await view.edit_media.callback(inter)
        await view.clear_fields.callback(inter)

        # Publish
        guild.channels[555] = AsyncMock(spec=discord.TextChannel)
        guild.channels[555].mention = "<#555>"
        inter.channel = guild.channels[555]
        await view.send_here_button.callback(inter)
