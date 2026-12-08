"""Interactive UI for configuring per-event passive audit log toggles."""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord

from core.auditlog import AUDITLOG_EVENTS, AuditEventSpec
from core.embeds import make_embed
from views.base import BaseView

if TYPE_CHECKING:
    from bot import Tg9Bot

BUTTONS_PER_ROW = 4


class AuditEventToggleButton(discord.ui.Button["AuditLogEventsView"]):
    """Button showing and flipping one audit log event's enabled state."""

    def __init__(self, spec: AuditEventSpec, enabled: bool, row: int) -> None:
        super().__init__(
            label=f"{spec.label}: {'ON' if enabled else 'OFF'}",
            style=discord.ButtonStyle.success if enabled else discord.ButtonStyle.secondary,
            emoji=spec.emoji,
            custom_id=f"audit_toggle_{spec.key}",
            row=row,
        )
        self.event_key = spec.key

    async def callback(self, interaction: discord.Interaction) -> None:
        assert self.view is not None
        await self.view.toggle_event(interaction, self.event_key)


class AuditBulkButton(discord.ui.Button["AuditLogEventsView"]):
    """Enable or disable all audit log events in one click."""

    def __init__(self, *, enable_all: bool, row: int) -> None:
        super().__init__(
            label="Enable All" if enable_all else "Disable All",
            style=discord.ButtonStyle.primary if enable_all else discord.ButtonStyle.danger,
            custom_id=f"audit_bulk_{'on' if enable_all else 'off'}",
            row=row,
        )
        self.enable_all = enable_all

    async def callback(self, interaction: discord.Interaction) -> None:
        assert self.view is not None
        await self.view.set_all(interaction, self.enable_all)


class AuditLogEventsView(BaseView):
    """Interactive view with per-event toggle buttons for passive audit logging."""

    denied_message = "You cannot interact with another administrator's audit log settings."

    def __init__(self, bot: Tg9Bot, guild: discord.Guild, invoker_id: int) -> None:
        super().__init__(invoker_id=invoker_id, timeout=300.0)
        self.bot = bot
        self.guild = guild
        self._event_states: dict[str, bool] = {}

    async def initialize(self) -> None:
        """Load current event states from the repository and build buttons."""
        self._event_states = await self.bot.guild_repo.get_auditlog_events(self.guild.id)
        self._rebuild_items()

    def _rebuild_items(self) -> None:
        self.clear_items()
        for index, spec in enumerate(AUDITLOG_EVENTS.values()):
            enabled = self._event_states.get(spec.key, spec.default_enabled)
            self.add_item(AuditEventToggleButton(spec, enabled, row=index // BUTTONS_PER_ROW))
        bulk_row = (len(AUDITLOG_EVENTS) - 1) // BUTTONS_PER_ROW + 1
        self.add_item(AuditBulkButton(enable_all=True, row=bulk_row))
        self.add_item(AuditBulkButton(enable_all=False, row=bulk_row))

    async def toggle_event(self, interaction: discord.Interaction, event_key: str) -> None:
        """Flip one event toggle and redraw."""
        new_state = not self._event_states.get(event_key, True)
        await self.bot.guild_repo.set_auditlog_event(self.guild.id, event_key, new_state)
        self._event_states[event_key] = new_state
        self._rebuild_items()
        embed = await self.build_embed()
        await interaction.response.edit_message(embed=embed, view=self)

    async def set_all(self, interaction: discord.Interaction, enabled: bool) -> None:
        """Enable or disable all audit log events at once."""
        updated = dict.fromkeys(AUDITLOG_EVENTS, enabled)
        await self.bot.guild_repo.set_all_auditlog_events(self.guild.id, updated)
        self._event_states = updated
        self._rebuild_items()
        embed = await self.build_embed()
        await interaction.response.edit_message(embed=embed, view=self)

    async def build_embed(self) -> discord.Embed:
        """Build summary embed showing the audit log channel and event states."""
        settings = await self.bot.guild_repo.get(self.guild.id)
        channel = (
            self.guild.get_channel(settings.auditlog_channel_id)
            if settings and settings.auditlog_channel_id
            else None
        )
        lines = []
        for spec in AUDITLOG_EVENTS.values():
            enabled = self._event_states.get(spec.key, spec.default_enabled)
            badge = "🟢 ON" if enabled else "🔴 OFF"
            lines.append(f"{spec.emoji} **{spec.label}** — {badge}\n-# {spec.description}")

        return make_embed(
            title=f"Audit Log Events — {self.guild.name}",
            description=(
                f"**Channel:** {channel.mention if channel else '*Not configured* (use `/auditlog channel`)'}\n\n"
                + "\n".join(lines)
            ),
            footer="Click any button below to toggle that event type.",
        )
