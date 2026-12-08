"""First-join onboarding welcome card and persistent quick-launch buttons."""

from __future__ import annotations

import discord

from core.context import bot_from
from core.db.models import RoleType
from core.embeds import error_embed, make_embed
from views.base import BaseView
from views.help import HelpMenuView
from views.setup import SetupWizardView


def build_onboarding_embed(guild: discord.Guild, prefix: str) -> discord.Embed:
    """Construct the concise welcome card posted when Tg9 joins a new server."""
    return make_embed(
        title=f"Thanks for adding Tg9 to {guild.name}!",
        description=(
            "Tg9 is ready out-of-the-box with moderation, warnings, cases, self-roles, "
            "reminders, polls, and passive audit logging.\n\n"
            f"• **Prefix:** `{prefix}` (slash commands `/` also work everywhere)\n"
            "• **Configure:** Run `/setup` or click **Launch Setup** below\n"
            "• **Modules:** Toggle features anytime with `/settings`\n"
            "• **Commands:** Browse everything with `/help`"
        ),
        footer="Tg9 Bot • Administrators can click Launch Setup to get started",
    )


class GuildOnboardingView(BaseView):
    """Persistent button view attached to the first-join onboarding card."""

    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Launch Setup",
        style=discord.ButtonStyle.primary,
        emoji="⚙️",
        custom_id="tg9:onboarding:setup",
    )
    async def launch_setup_button(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button[GuildOnboardingView],
    ) -> None:
        """Open the interactive setup wizard ephemerally for server administrators."""
        guild = interaction.guild
        if guild is None or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message(
                "This can only be used in a server.", ephemeral=True
            )
            return

        bot = bot_from(interaction)
        member = interaction.user
        is_allowed = (
            bot.config.is_owner(member.id)
            or member.guild_permissions.administrator
            or await bot.guild_repo.has_role_type(member, RoleType.ADMIN)
        )
        if not is_allowed:
            await interaction.response.send_message(
                embed=error_embed(
                    title="Administrator Required",
                    description="Only server administrators can run the setup wizard.",
                ),
                ephemeral=True,
            )
            return

        settings = await bot.guild_repo.get_or_create(
            guild.id,
            default_prefix=bot.config.prefix,
        )
        admin_roles = await bot.guild_repo.get_roles(guild.id, RoleType.ADMIN)
        mod_roles = await bot.guild_repo.get_roles(guild.id, RoleType.MOD)

        view = SetupWizardView(
            bot=bot,
            guild=guild,
            invoker_id=member.id,
            initial_settings=settings,
            initial_admin_roles=admin_roles,
            initial_mod_roles=mod_roles,
        )
        await interaction.response.send_message(
            embed=view.build_embed(),
            view=view,
            ephemeral=True,
        )

    @discord.ui.button(
        label="View Help",
        style=discord.ButtonStyle.secondary,
        emoji="📖",
        custom_id="tg9:onboarding:help",
    )
    async def view_help_button(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button[GuildOnboardingView],
    ) -> None:
        """Open the interactive help menu ephemerally."""
        bot = bot_from(interaction)
        view = HelpMenuView(bot=bot, invoker_id=interaction.user.id)
        await interaction.response.send_message(
            embed=view.build_home_embed(),
            view=view,
            ephemeral=True,
        )
