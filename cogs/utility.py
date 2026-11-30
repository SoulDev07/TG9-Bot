"""Staff utility commands: say, embed, slowmode and announcements."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

import discord
from discord.ext import commands

from core import checks
from core.context import GuildContext
from core.converters import SlowmodeConverter
from core.embeds import info_embed, make_embed, success_embed
from core.exceptions import UserFacingError
from core.logger import get_logger
from core.mentions import mentions_for
from core.modules import ModuleCog
from core.time import format_duration

if TYPE_CHECKING:
    from bot import Tg9Bot

logger = get_logger()


class AnnounceFlags(commands.FlagConverter):
    """Options for ``announce``; prefix usage is ``!announce #chan message: Hi title: News``."""

    message: str = commands.flag(description="Announcement text content")
    title: str = commands.flag(
        default="Server Announcement", description="Header title for the announcement"
    )
    ping: Literal["none", "everyone", "here"] = commands.flag(
        default="none", description="Mention to include: none, everyone, or here"
    )
    role: discord.Role | None = commands.flag(
        default=None, description="Optional role to ping with the announcement"
    )
    as_embed: bool = commands.flag(
        default=True, description="Send as a styled embed (True) or plain text (False)"
    )


class Utility(ModuleCog, name="utility"):
    """Staff Utility Commands"""

    module_name = "moderation"

    def __init__(self, bot: Tg9Bot) -> None:
        self.bot = bot

    @commands.hybrid_command(
        name="say",
        aliases=["echo"],
        description="The bot will say anything you want",
    )
    @discord.app_commands.default_permissions(manage_messages=True)
    @commands.guild_only()
    @checks.mod_or_permissions(manage_messages=True)
    async def say(self, ctx: GuildContext, *, sentence: str) -> None:
        """The bot will say anything you want."""
        await ctx.send(sentence, allowed_mentions=mentions_for(ctx.author))

    @commands.hybrid_command(
        name="embed",
        description="The bot will say anything you want in embeds",
    )
    @discord.app_commands.default_permissions(manage_messages=True)
    @commands.guild_only()
    @checks.mod_or_permissions(manage_messages=True)
    async def embed(self, ctx: GuildContext, *, sentence: str) -> None:
        """The bot will say anything you want in embeds."""
        await ctx.send(
            embed=success_embed(description=sentence), allowed_mentions=mentions_for(ctx.author)
        )

    @commands.hybrid_command(
        name="slowmode",
        aliases=["sm"],
        description="Inspect or adjust the slowmode delay for a text channel",
    )
    @discord.app_commands.default_permissions(manage_channels=True)
    @commands.guild_only()
    @checks.mod_or_permissions(manage_channels=True)
    @discord.app_commands.describe(
        duration="Slowmode (e.g. '10s', '5m', '1h', or raw seconds). Omit to inspect it.",
        channel="Target channel to inspect or modify (defaults to current channel).",
    )
    async def slowmode(
        self,
        ctx: GuildContext,
        duration: str | None = None,
        channel: discord.TextChannel | None = None,
    ) -> None:
        """Inspect or adjust the slowmode delay for a text channel."""
        # Converted explicitly: an optional converter parameter would silently turn a typo into
        # "show the current slowmode" instead of reporting the invalid value.
        seconds = await SlowmodeConverter().convert(ctx, duration) if duration else None
        target = channel or ctx.channel
        if not isinstance(target, discord.TextChannel | discord.Thread):
            raise UserFacingError(
                "Slowmode can only be configured for text channels and threads.",
                title="Invalid Channel",
            )

        if seconds is None:
            current = target.slowmode_delay
            description = (
                f"Slowmode is currently **disabled** in {target.mention}."
                if current == 0
                else f"Current slowmode in {target.mention} is set to "
                f"**{format_duration(current)}** (`{current}` seconds)."
            )
            await ctx.send(embed=info_embed(title="Slowmode Status", description=description))
            return

        if not target.permissions_for(ctx.guild.me).manage_channels:
            raise UserFacingError(
                f"I do not have `Manage Channels` permission in {target.mention}.",
                title="Missing Permissions",
            )

        await target.edit(slowmode_delay=seconds)
        logger.info(
            "slowmode_updated",
            guild_id=ctx.guild.id,
            channel_id=target.id,
            seconds=seconds,
            moderator=str(ctx.author),
        )
        if seconds == 0:
            await ctx.send(
                embed=success_embed(
                    title="Slowmode Disabled",
                    description=f"Slowmode has been **disabled** in {target.mention}.",
                )
            )
        else:
            await ctx.send(
                embed=success_embed(
                    title="Slowmode Updated",
                    description=(
                        f"Slowmode in {target.mention} has been set to "
                        f"**{format_duration(seconds)}** (`{seconds}s`)."
                    ),
                )
            )

    @commands.hybrid_command(
        name="announce",
        aliases=["broadcast"],
        description="Broadcast a structured announcement to a server channel",
    )
    @discord.app_commands.default_permissions(manage_messages=True)
    @commands.guild_only()
    @checks.admin_or_permissions(manage_messages=True)
    @discord.app_commands.describe(channel="Target text channel for the announcement")
    async def announce(
        self,
        ctx: GuildContext,
        channel: discord.TextChannel,
        *,
        flags: AnnounceFlags,
    ) -> None:
        """Broadcast a structured announcement to a server channel."""
        can_mention_all = ctx.author.guild_permissions.mention_everyone
        if flags.ping in ("everyone", "here") and not can_mention_all:
            raise UserFacingError(
                "You need `Mention Everyone` permission to include `@everyone` or `@here` pings.",
                title="Permission Denied",
            )
        role = flags.role
        if role is not None and not can_mention_all and not role.mentionable:
            raise UserFacingError(
                f"You do not have permission to mention {role.mention}.",
                title="Permission Denied",
            )

        bot_perms = channel.permissions_for(ctx.guild.me)
        if not bot_perms.send_messages:
            raise UserFacingError(
                f"I do not have permission to send messages in {channel.mention}.",
                title="Missing Permissions",
            )
        if flags.as_embed and not bot_perms.embed_links:
            raise UserFacingError(
                f"I require `Embed Links` permission in {channel.mention} to deliver embed "
                "announcements.",
                title="Missing Permissions",
            )

        mentions = []
        if flags.ping in ("everyone", "here"):
            mentions.append(f"@{flags.ping}")
        if role is not None:
            mentions.append(role.mention)
        mention_str = " ".join(mentions) if mentions else None

        allowed_mentions = discord.AllowedMentions(
            everyone=flags.ping in ("everyone", "here"),
            roles=[role] if role is not None else False,
            users=True,
        )

        try:
            if flags.as_embed:
                embed_obj = make_embed(
                    title=flags.title,
                    description=flags.message,
                    footer=f"Announced by {ctx.author.display_name}",
                )
                if ctx.guild.icon:
                    embed_obj.set_thumbnail(url=ctx.guild.icon.url)
                await channel.send(
                    content=mention_str, embed=embed_obj, allowed_mentions=allowed_mentions
                )
            else:
                body = f"## {flags.title}\n\n{flags.message}\n\n*— Posted by {ctx.author.mention}*"
                content = f"{mention_str}\n{body}" if mention_str else body
                await channel.send(content=content, allowed_mentions=allowed_mentions)
        except discord.Forbidden as exc:
            raise UserFacingError(
                f"I was forbidden from delivering the announcement to {channel.mention}.",
                title="Delivery Failed",
            ) from exc
        except discord.HTTPException as exc:
            raise UserFacingError(
                f"Failed to deliver announcement: `{exc}`", title="Delivery Error"
            ) from exc

        logger.info(
            "announcement_dispatched",
            guild_id=ctx.guild.id,
            channel_id=channel.id,
            author=str(ctx.author),
            ping=flags.ping,
            as_embed=flags.as_embed,
        )
        await ctx.send(
            embed=success_embed(
                title="Announcement Delivered",
                description=f"Successfully published announcement to {channel.mention}.",
            )
        )


async def setup(bot: Tg9Bot) -> None:
    await bot.add_cog(Utility(bot))
