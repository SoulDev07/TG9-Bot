"""Welcome messages for new members."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import discord
from discord.ext import commands

from core import checks
from core.context import GuildContext
from core.embeds import info_embed, success_embed
from core.exceptions import UserFacingError
from core.logger import get_logger
from core.modules import ModuleCog

if TYPE_CHECKING:
    from bot import Tg9Bot

logger = get_logger()

DEFAULT_WELCOME_MESSAGE = "Welcome to **{server}**, {user}! You are member #{member_count}."
MAX_TEMPLATE_LENGTH = 1000
VARIABLES = {
    "{user}": "Mentions the new member",
    "{username}": "The member's display name (no ping)",
    "{server}": "The server name",
    "{member_count}": "Current number of members",
}
_VARIABLE_PATTERN = re.compile(r"\{(user|username|server|member_count)\}")


def render_welcome(template: str, member: discord.Member) -> str:
    """Fill a welcome template for ``member``.

    Substitution is a single regex pass over the template, so text inside a username or server
    name that looks like a variable is never expanded a second time.
    """
    guild = member.guild
    values = {
        "user": member.mention,
        "username": member.display_name,
        "server": guild.name,
        "member_count": str(guild.member_count or len(guild.members)),
    }
    return _VARIABLE_PATTERN.sub(lambda match: values[match.group(1)], template)


class Welcome(ModuleCog, name="welcome"):
    """Welcome Messages"""

    module_name = "welcome"

    def __init__(self, bot: Tg9Bot) -> None:
        self.bot = bot

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        """Greet a new human member in the configured welcome channel."""
        if member.bot:
            return

        guild = member.guild
        settings = await self.bot.guild_repo.get(guild.id)
        if settings is None or settings.welcome_channel_id is None:
            return
        if not await self.bot.guild_repo.is_module_enabled(guild.id, self.module_name):
            return

        channel = guild.get_channel(settings.welcome_channel_id)
        if not isinstance(channel, discord.TextChannel):
            return
        if not channel.permissions_for(guild.me).send_messages:
            logger.warning("welcome_missing_permissions", guild_id=guild.id, channel_id=channel.id)
            return

        content = render_welcome(settings.welcome_message or DEFAULT_WELCOME_MESSAGE, member)
        try:
            await channel.send(
                content,
                allowed_mentions=discord.AllowedMentions(
                    users=[member], everyone=False, roles=False
                ),
            )
        except discord.HTTPException as exc:
            logger.warning("welcome_send_failed", guild_id=guild.id, error=str(exc))

    @commands.hybrid_group(
        name="welcome",
        description="Configure the welcome message for new members",
    )
    @discord.app_commands.default_permissions(manage_guild=True)
    @commands.guild_only()
    @checks.admin_or_permissions(manage_guild=True)
    async def welcome(self, ctx: GuildContext) -> None:
        """Show the current welcome configuration."""
        if ctx.invoked_subcommand is not None:
            return

        settings = await self.bot.guild_repo.get_or_create(ctx.guild.id, self.bot.config.prefix)
        channel = (
            ctx.guild.get_channel(settings.welcome_channel_id)
            if settings.welcome_channel_id
            else None
        )
        variables = "\n".join(f"`{name}`: {desc}" for name, desc in VARIABLES.items())
        await ctx.send(
            embed=info_embed(
                title="Welcome Configuration",
                fields=[
                    ("Channel", channel.mention if channel else "Not configured", True),
                    (
                        "Message",
                        f"```{settings.welcome_message or DEFAULT_WELCOME_MESSAGE}```",
                        False,
                    ),
                    ("Variables", variables, False),
                ],
                footer="Use /welcome channel, /welcome message and /welcome test",
            )
        )

    @welcome.command(name="channel", description="Set or clear the welcome channel")
    @discord.app_commands.describe(channel="Channel to greet members in (omit to disable)")
    @commands.guild_only()
    @checks.admin_or_permissions(manage_guild=True)
    async def welcome_channel(
        self, ctx: GuildContext, channel: discord.TextChannel | None = None
    ) -> None:
        """Set or clear the welcome channel."""
        await self.bot.guild_repo.get_or_create(ctx.guild.id, self.bot.config.prefix)
        await self.bot.guild_repo.set_welcome_channel(ctx.guild.id, channel.id if channel else None)
        if channel is None:
            await ctx.send(embed=success_embed(description="Welcome messages are now disabled."))
            return
        await ctx.send(
            embed=success_embed(description=f"New members will be greeted in {channel.mention}.")
        )

    @welcome.command(name="message", description="View, set or reset the welcome message")
    @discord.app_commands.describe(
        text="New template (supports {user}, {username}, {server}, {member_count}); "
        "'reset' restores the default",
    )
    @commands.guild_only()
    @checks.admin_or_permissions(manage_guild=True)
    async def welcome_message(self, ctx: GuildContext, *, text: str | None = None) -> None:
        """View, set or reset the welcome message template."""
        settings = await self.bot.guild_repo.get_or_create(ctx.guild.id, self.bot.config.prefix)

        if text is None:
            await ctx.send(
                embed=info_embed(
                    title="Welcome Message",
                    description=f"```{settings.welcome_message or DEFAULT_WELCOME_MESSAGE}```",
                )
            )
            return

        if text.strip().lower() == "reset":
            await self.bot.guild_repo.set_welcome_message(ctx.guild.id, None)
            await ctx.send(embed=success_embed(description="Welcome message reset to default."))
            return

        if len(text) > MAX_TEMPLATE_LENGTH:
            raise UserFacingError(
                f"Welcome messages are limited to {MAX_TEMPLATE_LENGTH} characters."
            )

        await self.bot.guild_repo.set_welcome_message(ctx.guild.id, text)
        await ctx.send(embed=success_embed(description="Welcome message updated."))

    @welcome.command(name="test", description="Preview the welcome message as if you just joined")
    @commands.guild_only()
    @checks.admin_or_permissions(manage_guild=True)
    async def welcome_test(self, ctx: GuildContext) -> None:
        """Render the welcome message for the invoker without pinging anyone."""
        settings = await self.bot.guild_repo.get_or_create(ctx.guild.id, self.bot.config.prefix)
        content = render_welcome(settings.welcome_message or DEFAULT_WELCOME_MESSAGE, ctx.author)
        await ctx.send(content, allowed_mentions=discord.AllowedMentions.none())


async def setup(bot: Tg9Bot) -> None:
    await bot.add_cog(Welcome(bot))
