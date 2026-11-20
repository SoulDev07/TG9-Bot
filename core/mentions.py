"""Allowed-mention policies that stop the bot from being used to mass-ping."""

from __future__ import annotations

import discord

SAFE_MENTIONS = discord.AllowedMentions(
    everyone=False,
    roles=False,
    users=True,
    replied_user=False,
)
"""Bot-wide default: user pings only; never ``@everyone``/``@here`` or role pings."""


def mentions_for(member: discord.Member) -> discord.AllowedMentions:
    """Return mention rules for echoing a member's text through the bot.

    Mass pings are only permitted when the invoker could have sent them themselves.
    """
    can_mass_ping = member.guild_permissions.mention_everyone
    return discord.AllowedMentions(
        everyone=can_mass_ping,
        roles=can_mass_ping,
        users=True,
        replied_user=False,
    )
