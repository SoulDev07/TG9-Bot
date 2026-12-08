"""Passive server event audit logging cog and configuration commands."""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord
from discord.ext import commands

from core import checks
from core.context import GuildContext
from core.embeds import EmbedColor, success_embed
from core.modules import ModuleCog
from services.auditlog import truncate
from views.auditlog import AuditLogEventsView

if TYPE_CHECKING:
    from bot import Tg9Bot


def _user_label(user: discord.abc.User) -> str:
    return f"{user.mention} (`{discord.utils.escape_markdown(str(user))}` · `{user.id}`)"


class AuditLog(ModuleCog, name="auditlog"):
    """Passive Server Event Audit Logging"""

    module_name = "auditlog"

    def __init__(self, bot: Tg9Bot) -> None:
        self.bot = bot
        self.service = bot.auditlog

    async def _is_audit_channel(self, guild_id: int, channel_id: int) -> bool:
        settings = await self.bot.guild_repo.get(guild_id)
        return settings is not None and settings.auditlog_channel_id == channel_id

    # ── Configuration Commands ──────────────────────────────────────────

    @commands.hybrid_group(
        name="auditlog",
        aliases=["serverlog"],
        description="Configure passive server event audit logging",
        fallback="status",
    )
    @discord.app_commands.default_permissions(manage_guild=True)
    @commands.guild_only()
    @checks.admin_or_permissions(manage_guild=True)
    async def auditlog(self, ctx: GuildContext) -> None:
        """Show current audit log settings and interactive event toggles."""
        await self._open_events_view(ctx)

    @auditlog.command(
        name="channel",
        description="Set or clear the channel used for passive audit logs",
    )
    @discord.app_commands.describe(channel="Channel to post audit logs in (omit to disable)")
    @commands.guild_only()
    @checks.admin_or_permissions(manage_guild=True)
    async def auditlog_channel(
        self, ctx: GuildContext, channel: discord.TextChannel | None = None
    ) -> None:
        """Set or disable the passive audit log channel."""
        await self.bot.guild_repo.get_or_create(ctx.guild.id, self.bot.config.prefix)
        await self.bot.guild_repo.set_auditlog_channel(
            ctx.guild.id, channel.id if channel else None
        )
        if channel is None:
            await ctx.send(
                embed=success_embed(description="Passive audit logging is now disabled.")
            )
            return
        await ctx.send(
            embed=success_embed(
                description=f"Passive server events will be logged in {channel.mention}."
            )
        )

    @auditlog.command(
        name="events",
        description="Toggle which server events are recorded in the audit log",
    )
    @commands.guild_only()
    @checks.admin_or_permissions(manage_guild=True)
    async def auditlog_events(self, ctx: GuildContext) -> None:
        """Open the interactive per-event toggle dashboard."""
        await self._open_events_view(ctx)

    async def _open_events_view(self, ctx: GuildContext) -> None:
        view = AuditLogEventsView(bot=self.bot, guild=ctx.guild, invoker_id=ctx.author.id)
        await view.initialize()
        embed = await view.build_embed()
        msg = await ctx.send(embed=embed, view=view, ephemeral=True)
        view.message = msg

    # ── Message Listeners ───────────────────────────────────────────────

    @commands.Cog.listener()
    async def on_message_edit(self, before: discord.Message, after: discord.Message) -> None:
        if before.guild is None or before.author.bot:
            return
        if before.content == after.content:
            return
        if await self._is_audit_channel(before.guild.id, before.channel.id):
            return

        jump = f"[Jump to message]({after.jump_url})"
        await self.service.log_event(
            before.guild,
            "message_edit",
            title="✏️ Message Edited",
            description=f"**Author:** {_user_label(before.author)}\n**Channel:** <#{before.channel.id}> · {jump}",
            color=EmbedColor.WARNING,
            fields=[
                ("Before", truncate(before.content), False),
                ("After", truncate(after.content), False),
            ],
            footer=f"Message ID: {before.id}",
        )

    @commands.Cog.listener()
    async def on_message_delete(self, message: discord.Message) -> None:
        if message.guild is None or message.author.bot:
            return
        if await self._is_audit_channel(message.guild.id, message.channel.id):
            return

        fields: list[tuple[str, str, bool]] = [
            ("Content", truncate(message.content), False),
        ]
        if message.attachments:
            names = ", ".join(a.filename for a in message.attachments[:10])
            fields.append(("Attachments", truncate(names), False))

        await self.service.log_event(
            message.guild,
            "message_delete",
            title="🗑️ Message Deleted",
            description=f"**Author:** {_user_label(message.author)}\n**Channel:** <#{message.channel.id}>",
            color=EmbedColor.ERROR,
            fields=fields,
            footer=f"Message ID: {message.id}",
        )

    @commands.Cog.listener()
    async def on_bulk_message_delete(self, messages: list[discord.Message]) -> None:
        if not messages:
            return
        sample = messages[0]
        if sample.guild is None:
            return
        if await self._is_audit_channel(sample.guild.id, sample.channel.id):
            return

        previews = [
            f"• **{discord.utils.escape_markdown(str(m.author))}**: {truncate(m.content, 120)}"
            for m in messages[:5]
        ]
        if len(messages) > 5:
            previews.append(f"*…and {len(messages) - 5} more*")

        await self.service.log_event(
            sample.guild,
            "message_bulk_delete",
            title="🧹 Bulk Message Delete",
            description=(
                f"**Channel:** <#{sample.channel.id}>\n"
                f"**Count:** `{len(messages)}` cached messages deleted"
            ),
            color=EmbedColor.ERROR,
            fields=[("Sample", "\n".join(previews), False)],
        )

    # ── Member Listeners ────────────────────────────────────────────────

    @commands.Cog.listener()
    async def on_member_join(self, member: discord.Member) -> None:
        tag = " `[Bot]`" if member.bot else ""
        await self.service.log_event(
            member.guild,
            "member_join",
            title=f"📥 Member Joined{tag}",
            description=_user_label(member),
            color=EmbedColor.SUCCESS,
            fields=[
                ("Account Created", discord.utils.format_dt(member.created_at, "R"), True),
                (
                    "Member Count",
                    str(member.guild.member_count or len(member.guild.members)),
                    True,
                ),
            ],
            thumbnail=member.display_avatar.url,
            footer=f"User ID: {member.id}",
        )

    @commands.Cog.listener()
    async def on_member_remove(self, member: discord.Member) -> None:
        roles = [r.mention for r in member.roles if not r.is_default()]
        fields: list[tuple[str, str, bool]] = []
        if member.joined_at:
            fields.append(("Joined", discord.utils.format_dt(member.joined_at, "R"), True))
        if roles:
            fields.append(("Roles", truncate(", ".join(roles[:20]), 900), False))

        await self.service.log_event(
            member.guild,
            "member_leave",
            title="📤 Member Left",
            description=_user_label(member),
            color=EmbedColor.WARNING,
            fields=fields or None,
            thumbnail=member.display_avatar.url,
            footer=f"User ID: {member.id}",
        )

    @commands.Cog.listener()
    async def on_member_update(self, before: discord.Member, after: discord.Member) -> None:
        if before.nick != after.nick:
            await self.service.log_event(
                after.guild,
                "nickname_update",
                title="🏷️ Nickname Changed",
                description=_user_label(after),
                color=EmbedColor.INFO,
                fields=[
                    ("Before", before.nick or "*None*", True),
                    ("After", after.nick or "*None*", True),
                ],
                footer=f"User ID: {after.id}",
            )

        if before.roles != after.roles:
            before_set = set(before.roles)
            after_set = set(after.roles)
            added = [r for r in after.roles if r not in before_set and not r.is_default()]
            removed = [r for r in before.roles if r not in after_set and not r.is_default()]
            if added or removed:
                fields: list[tuple[str, str, bool]] = []
                if added:
                    fields.append(("Added", ", ".join(r.mention for r in added), False))
                if removed:
                    fields.append(("Removed", ", ".join(r.mention for r in removed), False))
                await self.service.log_event(
                    after.guild,
                    "role_change",
                    title="🎭 Member Roles Updated",
                    description=_user_label(after),
                    color=EmbedColor.INFO,
                    fields=fields,
                    footer=f"User ID: {after.id}",
                )

    # ── Guild Role Listeners ────────────────────────────────────────────

    @commands.Cog.listener()
    async def on_guild_role_create(self, role: discord.Role) -> None:
        await self.service.log_event(
            role.guild,
            "role_change",
            title="🎭 Role Created",
            description=f"{role.mention} (`{discord.utils.escape_markdown(role.name)}`)",
            color=EmbedColor.SUCCESS,
            footer=f"Role ID: {role.id}",
        )

    @commands.Cog.listener()
    async def on_guild_role_delete(self, role: discord.Role) -> None:
        await self.service.log_event(
            role.guild,
            "role_change",
            title="🎭 Role Deleted",
            description=f"`{discord.utils.escape_markdown(role.name)}`",
            color=EmbedColor.ERROR,
            footer=f"Role ID: {role.id}",
        )

    @commands.Cog.listener()
    async def on_guild_role_update(self, before: discord.Role, after: discord.Role) -> None:
        changes: list[str] = []
        if before.name != after.name:
            changes.append(f"**Name:** `{before.name}` → `{after.name}`")
        if before.color != after.color:
            changes.append(f"**Color:** `{before.color}` → `{after.color}`")
        if before.hoist != after.hoist:
            changes.append(f"**Hoisted:** `{before.hoist}` → `{after.hoist}`")
        if before.mentionable != after.mentionable:
            changes.append(f"**Mentionable:** `{before.mentionable}` → `{after.mentionable}`")
        if before.permissions != after.permissions:
            changes.append("**Permissions:** Updated")
        if not changes:
            return

        await self.service.log_event(
            after.guild,
            "role_change",
            title="🎭 Role Updated",
            description=f"{after.mention}\n" + "\n".join(changes),
            color=EmbedColor.INFO,
            footer=f"Role ID: {after.id}",
        )

    # ── Guild Channel Listeners ─────────────────────────────────────────

    @commands.Cog.listener()
    async def on_guild_channel_create(self, channel: discord.abc.GuildChannel) -> None:
        await self.service.log_event(
            channel.guild,
            "channel_change",
            title="📁 Channel Created",
            description=f"{channel.mention} (`{discord.utils.escape_markdown(channel.name)}`)",
            color=EmbedColor.SUCCESS,
            footer=f"Channel ID: {channel.id}",
        )

    @commands.Cog.listener()
    async def on_guild_channel_delete(self, channel: discord.abc.GuildChannel) -> None:
        await self.service.log_event(
            channel.guild,
            "channel_change",
            title="📁 Channel Deleted",
            description=f"`#{discord.utils.escape_markdown(channel.name)}`",
            color=EmbedColor.ERROR,
            footer=f"Channel ID: {channel.id}",
        )

    @commands.Cog.listener()
    async def on_guild_channel_update(
        self, before: discord.abc.GuildChannel, after: discord.abc.GuildChannel
    ) -> None:
        changes: list[str] = []
        if before.name != after.name:
            changes.append(f"**Name:** `{before.name}` → `{after.name}`")
        if before.category != after.category:
            before_cat = before.category.name if before.category else "None"
            after_cat = after.category.name if after.category else "None"
            changes.append(f"**Category:** `{before_cat}` → `{after_cat}`")
        if isinstance(before, discord.TextChannel) and isinstance(after, discord.TextChannel):
            if before.topic != after.topic:
                changes.append("**Topic:** Updated")
            if before.slowmode_delay != after.slowmode_delay:
                changes.append(
                    f"**Slowmode:** `{before.slowmode_delay}s` → `{after.slowmode_delay}s`"
                )
            if before.nsfw != after.nsfw:
                changes.append(f"**NSFW:** `{before.nsfw}` → `{after.nsfw}`")
        if not changes:
            return

        await self.service.log_event(
            after.guild,
            "channel_change",
            title="📁 Channel Updated",
            description=f"{after.mention}\n" + "\n".join(changes),
            color=EmbedColor.INFO,
            footer=f"Channel ID: {after.id}",
        )


async def setup(bot: Tg9Bot) -> None:
    await bot.add_cog(AuditLog(bot))
