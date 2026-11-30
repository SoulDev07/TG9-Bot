"""Comprehensive message cleanup and purge suite."""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

import discord
from discord.ext import commands

from core import checks
from core.context import GuildContext
from core.converters import Snowflake
from core.embeds import success_embed
from core.logger import get_logger
from core.modules import ModuleCog
from services.cleanup import (
    purge_bot_messages,
    purge_channel,
    purge_containing_text,
    purge_embed_messages,
    purge_file_messages,
    purge_messages_after,
    purge_user_messages,
)

if TYPE_CHECKING:
    from bot import Tg9Bot

logger = get_logger()

MAX_PURGE = 1000
Amount = commands.Range[int, 1, MAX_PURGE]


async def _remove_invocation(ctx: GuildContext) -> None:
    """Delete the prefix command message so it is not counted among the purged messages."""
    if ctx.interaction is None:
        with contextlib.suppress(discord.NotFound, discord.Forbidden):
            await ctx.message.delete()


async def _report(ctx: GuildContext, title: str, description: str) -> None:
    await ctx.send(embed=success_embed(title=title, description=description), delete_after=5)


class Cleanup(ModuleCog, name="cleanup"):
    """Message Cleanup & Purge Commands"""

    module_name = "cleanup"

    def __init__(self, bot: Tg9Bot) -> None:
        self.bot = bot

    @commands.hybrid_group(
        name="purge",
        aliases=["clear", "clean"],
        description="Comprehensive message cleanup and purge suite",
        invoke_without_command=True,
    )
    @discord.app_commands.describe(amount="Number of recent messages to purge (default: 10)")
    @discord.app_commands.default_permissions(manage_messages=True)
    @commands.guild_only()
    @commands.bot_has_permissions(manage_messages=True, read_message_history=True)
    @checks.mod_or_permissions(manage_messages=True)
    async def purge(self, ctx: GuildContext, amount: Amount = 10) -> None:
        """Clean up recent messages in the current channel."""
        if ctx.invoked_subcommand is None:
            await self._purge_recent(ctx, amount)

    async def _purge_recent(self, ctx: GuildContext, amount: int) -> None:
        await _remove_invocation(ctx)
        count = await purge_channel(
            ctx.channel, amount=amount, reason=f"Purge requested by {ctx.author}"
        )
        await _report(ctx, "Chat Cleared", f"**{ctx.author}** cleared **{count}** messages.")

    @purge.command(
        name="messages",
        description="Delete a specified number of recent messages",
    )
    @discord.app_commands.describe(amount="Number of recent messages to purge (1 to 1000)")
    @commands.guild_only()
    @checks.mod_or_permissions(manage_messages=True)
    async def purge_messages(self, ctx: GuildContext, amount: Amount = 10) -> None:
        """Delete a specified number of recent messages."""
        await self._purge_recent(ctx, amount)

    @purge.command(
        name="user",
        description="Delete messages strictly from a targeted user within the recent window",
    )
    @discord.app_commands.describe(
        member="Target user whose messages should be purged",
        amount="Maximum number of messages to scan (default: 100)",
    )
    @commands.guild_only()
    @checks.mod_or_permissions(manage_messages=True)
    async def purge_user(
        self,
        ctx: GuildContext,
        member: discord.Member | discord.User,
        amount: Amount = 100,
    ) -> None:
        """Delete messages strictly from a targeted user within the recent window."""
        await _remove_invocation(ctx)
        count = await purge_user_messages(
            ctx.channel,
            user_id=member.id,
            amount=amount,
            reason=f"Purge user {member} requested by {ctx.author}",
        )
        await _report(
            ctx, "User Messages Cleared", f"Cleared **{count}** messages from {member.mention}."
        )

    @purge.command(
        name="bot",
        description="Clean up messages sent by bots and bot command invocations",
    )
    @discord.app_commands.describe(
        amount="Maximum number of messages to scan (default: 100)",
        prefix="Optional custom command prefix to clean (default: server prefix)",
    )
    @commands.guild_only()
    @checks.mod_or_permissions(manage_messages=True)
    async def purge_bot(
        self,
        ctx: GuildContext,
        amount: Amount = 100,
        prefix: str | None = None,
    ) -> None:
        """Clean up only bot commands and bot responses."""
        resolved_prefix = prefix or await self.bot.guild_repo.get_prefix(ctx.guild.id, default="!")
        await _remove_invocation(ctx)
        count = await purge_bot_messages(
            ctx.channel,
            amount=amount,
            prefix=resolved_prefix,
            reason=f"Purge bot messages requested by {ctx.author}",
        )
        await _report(
            ctx, "Bot Messages Cleared", f"Cleared **{count}** bot messages and commands."
        )

    @purge.command(
        name="contains",
        description="Clear messages containing specific words or spam patterns",
    )
    @discord.app_commands.describe(
        text="The keyword, link, or phrase to match against",
        amount="Maximum number of messages to scan (default: 100)",
    )
    @commands.guild_only()
    @checks.mod_or_permissions(manage_messages=True)
    async def purge_contains(
        self,
        ctx: GuildContext,
        text: commands.Range[str, 1, 100],
        amount: Amount = 100,
    ) -> None:
        """Clear messages containing specific words or spam patterns."""
        await _remove_invocation(ctx)
        count = await purge_containing_text(
            ctx.channel,
            text=text,
            amount=amount,
            reason=f"Purge text matching '{text}' requested by {ctx.author}",
        )
        await _report(
            ctx, "Pattern Messages Cleared", f"Cleared **{count}** messages containing `{text}`."
        )

    @purge.command(
        name="embeds",
        description="Delete messages containing rich links, embeds, or cards",
    )
    @discord.app_commands.describe(amount="Maximum number of messages to scan (default: 100)")
    @commands.guild_only()
    @checks.mod_or_permissions(manage_messages=True)
    async def purge_embeds(self, ctx: GuildContext, amount: Amount = 100) -> None:
        """Delete messages containing rich link previews or embeds."""
        await _remove_invocation(ctx)
        count = await purge_embed_messages(
            ctx.channel, amount=amount, reason=f"Purge embeds requested by {ctx.author}"
        )
        await _report(
            ctx,
            "Embed Messages Cleared",
            f"Cleared **{count}** messages containing embeds or link previews.",
        )

    @purge.command(
        name="files",
        description="Delete image spam, uploads, or file attachments",
    )
    @discord.app_commands.describe(amount="Maximum number of messages to scan (default: 100)")
    @commands.guild_only()
    @checks.mod_or_permissions(manage_messages=True)
    async def purge_files(self, ctx: GuildContext, amount: Amount = 100) -> None:
        """Delete image spam or file attachments."""
        await _remove_invocation(ctx)
        count = await purge_file_messages(
            ctx.channel, amount=amount, reason=f"Purge files requested by {ctx.author}"
        )
        await _report(
            ctx,
            "File Uploads Cleared",
            f"Cleared **{count}** messages with attachments or file uploads.",
        )

    @purge.command(
        name="after",
        description="Clean all messages posted between a target message ID and the current time",
    )
    @discord.app_commands.describe(
        message_id="The target Discord message ID to clean after",
        limit="Maximum number of messages to purge (default: 500)",
    )
    @commands.guild_only()
    @checks.mod_or_permissions(manage_messages=True)
    async def purge_after(
        self,
        ctx: GuildContext,
        message_id: Snowflake,
        limit: Amount = 500,
    ) -> None:
        """Clean all messages posted between a target message ID and the current time."""
        await _remove_invocation(ctx)
        count = await purge_messages_after(
            ctx.channel,
            message_id=message_id,
            limit=limit,
            reason=f"Purge after message {message_id} requested by {ctx.author}",
        )
        await _report(
            ctx,
            "Messages Cleared",
            f"Cleared **{count}** messages posted after message ID `{message_id}`.",
        )


async def setup(bot: Tg9Bot) -> None:
    await bot.add_cog(Cleanup(bot))
