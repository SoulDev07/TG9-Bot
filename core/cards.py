"""Components V2 cards for moderation cases."""

from __future__ import annotations

from typing import TYPE_CHECKING

import discord

from core.embeds import EmbedColor

if TYPE_CHECKING:
    from core.db.models import ModCase

MAX_REASON_LENGTH = 1500
"""Reasons are cut to this length so a card stays well under the 4000-character display limit."""

NO_MENTIONS = discord.AllowedMentions.none()
"""Cards render user-supplied text, so they must never ping anyone."""

_ACTION_COLORS = {
    "warn": EmbedColor.WARNING,
    "kick": 0xFFA500,
    "ban": EmbedColor.ERROR,
    "unban": EmbedColor.SUCCESS,
    "timeout": EmbedColor.WARNING,
}


def _identity(user: discord.User | discord.Member | None, fallback_id: int, label: str) -> str:
    if user is None:
        return f"{label} ID: {fallback_id}"
    return f"{discord.utils.escape_markdown(str(user))} ({user.id})"


def modlog_case_card(
    case: ModCase,
    user: discord.User | discord.Member | None = None,
    moderator: discord.User | discord.Member | None = None,
) -> discord.ui.LayoutView:
    """Build a read-only Components V2 card for a recorded moderation case.

    Send it with ``view=`` and ``allowed_mentions=NO_MENTIONS``; V2 messages cannot carry
    ``content`` or embeds.
    """
    reason = case.reason
    if len(reason) > MAX_REASON_LENGTH:
        reason = reason[: MAX_REASON_LENGTH - 1] + "…"

    container: discord.ui.Container[discord.ui.LayoutView] = discord.ui.Container(
        discord.ui.TextDisplay(f"## Case #{case.case_number} · {case.action.upper()}"),
        discord.ui.Separator(),
        discord.ui.TextDisplay(
            f"**Target**\n{_identity(user, case.user_id, 'User')}\n"
            f"**Moderator**\n{_identity(moderator, case.moderator_id, 'Moderator')}"
        ),
        discord.ui.Separator(),
        discord.ui.TextDisplay(f"**Reason**\n{reason}"),
        discord.ui.Separator(visible=False),
        discord.ui.TextDisplay(
            f"-# Case ID {case.id} · {discord.utils.format_dt(case.created_at, 'f')}"
        ),
        accent_colour=_ACTION_COLORS.get(case.action.lower(), EmbedColor.INFO),
    )
    view = discord.ui.LayoutView(timeout=None)
    view.add_item(container)
    return view
