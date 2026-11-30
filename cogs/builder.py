"""Interactive embed builder and bot message editing commands."""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord.ext import commands

from core import checks
from core.context import GuildContext
from core.converters import Snowflake
from core.embeds import error_embed, success_embed
from core.exceptions import UserFacingError
from core.logger import get_logger
from views.builder import EmbedBuilderView

if TYPE_CHECKING:
    from bot import Tg9Bot

logger = get_logger()


class EditMessageFlags(commands.FlagConverter):
    """Options for ``edit message``; prefix usage is ``!edit message <id> content: New text``."""

    content: str = commands.flag(description="The new text content for the message")
    channel: discord.TextChannel | None = commands.flag(
        default=None, description="The channel containing the message (defaults to this one)"
    )


async def fetch_own_message(
    ctx: GuildContext, message_id: int, channel: discord.TextChannel | None
) -> tuple[discord.TextChannel | discord.Thread, discord.Message]:
    """Fetch a message the bot itself sent, or raise a user-facing error explaining why not."""
    target = channel or ctx.channel
    if not isinstance(target, discord.TextChannel | discord.Thread):
        raise UserFacingError("Invalid channel provided.")

    try:
        message = await target.fetch_message(message_id)
    except discord.NotFound as exc:
        raise UserFacingError(f"Message `{message_id}` was not found in {target.mention}.") from exc
    except discord.Forbidden as exc:
        raise UserFacingError(
            f"I do not have permission to read messages in {target.mention}."
        ) from exc

    if message.author.id != ctx.guild.me.id:
        raise UserFacingError("I can only edit messages sent by me.")
    return target, message


class Builder(commands.Cog, name="builder"):
    """Interactive Embed Builder & Message Editor"""

    def __init__(self, bot: Tg9Bot) -> None:
        self.bot = bot

    @commands.hybrid_command(
        name="builder",
        aliases=["embedbuilder"],
        description="Launch the interactive modal-based embed builder with live preview",
    )
    @discord.app_commands.describe(title="Optional initial title for the embed")
    @discord.app_commands.default_permissions(manage_messages=True)
    @commands.guild_only()
    @checks.mod_or_permissions(manage_messages=True)
    async def builder(self, ctx: GuildContext, *, title: str | None = None) -> None:
        """Launch the interactive modal-based embed builder with live preview."""
        initial_embed = discord.Embed(
            title=title or "New Embed",
            description="Click **Content** to edit description, **Add Field** for sections, or **Images** for banners.",
            color=discord.Color(0x5865F2),
        )
        view = EmbedBuilderView(invoker_id=ctx.author.id, existing_embed=initial_embed)
        view.message = await ctx.send(
            content="### 🛠️ Interactive Embed Builder (Live Preview)",
            embed=initial_embed,
            view=view,
            ephemeral=True,
        )

    @commands.hybrid_group(
        name="edit",
        description="Edit past messages or embeds sent by the bot",
    )
    @discord.app_commands.default_permissions(manage_messages=True)
    @commands.guild_only()
    @checks.mod_or_permissions(manage_messages=True)
    async def edit_group(self, ctx: GuildContext) -> None:
        """Manage and edit messages previously sent by the bot."""
        if ctx.invoked_subcommand is None:
            await ctx.send(
                embed=error_embed(
                    title="Invalid Subcommand",
                    description=(
                        "Available subcommands:\n"
                        "• `/edit message <message_id> <content> [channel]`\n"
                        "• `/edit embed <message_id> [channel]`"
                    ),
                ),
                ephemeral=True,
            )

    @edit_group.command(
        name="message",
        description="Edit the text content of a message previously sent by the bot",
    )
    @discord.app_commands.describe(message_id="The numeric ID of the bot message to edit")
    @commands.guild_only()
    @checks.mod_or_permissions(manage_messages=True)
    async def edit_message(
        self,
        ctx: GuildContext,
        message_id: Snowflake,
        *,
        flags: EditMessageFlags,
    ) -> None:
        """Edit the text content of a message previously sent by the bot."""
        target_channel, target_msg = await fetch_own_message(ctx, message_id, flags.channel)

        try:
            await target_msg.edit(content=flags.content)
        except discord.Forbidden as exc:
            raise UserFacingError("Missing permissions to edit message.") from exc
        except discord.HTTPException as exc:
            raise UserFacingError(f"Failed to edit message: `{exc}`") from exc

        logger.info("bot_message_edited", message_id=message_id, editor=str(ctx.author))
        await ctx.send(
            embed=success_embed(
                title="Message Edited",
                description=(
                    f"Successfully edited [message `{message_id}`]({target_msg.jump_url}) "
                    f"in {target_channel.mention}."
                ),
            ),
            ephemeral=True,
        )

    @edit_group.command(
        name="embed",
        description="Launch the interactive editor to modify an existing bot embed",
    )
    @discord.app_commands.describe(
        message_id="The numeric ID of the embed message to edit",
        channel="The channel containing the message (defaults to current channel)",
    )
    @commands.guild_only()
    @checks.mod_or_permissions(manage_messages=True)
    async def edit_embed(
        self,
        ctx: GuildContext,
        message_id: Snowflake,
        channel: discord.TextChannel | None = None,
    ) -> None:
        """Launch the interactive editor to modify an existing bot embed."""
        _, target_msg = await fetch_own_message(ctx, message_id, channel)
        if not target_msg.embeds:
            raise UserFacingError(f"Message `{message_id}` does not contain any embeds.")

        existing_embed = target_msg.embeds[0]
        view = EmbedBuilderView(
            invoker_id=ctx.author.id,
            existing_embed=existing_embed,
            target_message=target_msg,
        )
        view.message = await ctx.send(
            content=f"### 🛠️ Editing Embed for Message [`{message_id}`]({target_msg.jump_url})",
            embed=existing_embed,
            view=view,
            ephemeral=True,
        )


async def setup(bot: Tg9Bot) -> None:
    await bot.add_cog(Builder(bot))
