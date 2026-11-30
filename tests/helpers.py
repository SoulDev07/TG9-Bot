"""Lightweight Discord fakes shared by the test suite."""

from __future__ import annotations

import asyncio
from functools import total_ordering
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import discord

GUILD_ID = 1000
GUILD_OWNER_ID = 1
BOT_ID = 2
MODERATOR_ID = 3


@total_ordering
class FakeRole:
    """Role with Discord's ordering semantics (higher position outranks lower)."""

    def __init__(self, position: int, role_id: int | None = None) -> None:
        self.position = position
        self.id = role_id if role_id is not None else position
        self.mention = f"<@&{self.id}>"
        self.name = f"role{self.id}"
        self.managed = False
        self.permissions = SimpleNamespace(value=0)

    def __eq__(self, other: object) -> bool:
        return isinstance(other, FakeRole) and self.position == other.position

    def __lt__(self, other: FakeRole) -> bool:
        return self.position < other.position

    def __hash__(self) -> int:
        return hash(self.position)

    def is_default(self) -> bool:
        return self.position == 0


def make_member(
    user_id: int,
    position: int = 1,
    *,
    guild: Any = None,
    roles: list[FakeRole] | None = None,
) -> MagicMock:
    """Create a ``discord.Member`` double whose moderation calls are awaitable mocks."""
    member = MagicMock(spec=discord.Member)
    member.id = user_id
    member.top_role = FakeRole(position)
    member.roles = roles if roles is not None else [member.top_role]
    member.bot = False
    member.mention = f"<@{user_id}>"
    member.display_name = f"user{user_id}"
    member.guild = guild
    member.send = AsyncMock()
    member.timeout = AsyncMock()
    member.kick = AsyncMock()
    member.ban = AsyncMock()
    member.__str__.return_value = f"user{user_id}"  # type: ignore[attr-defined]
    return member


class FakeGuild:
    """Minimal guild double covering what the moderation services touch."""

    def __init__(self, bot_member: MagicMock) -> None:
        self.id = GUILD_ID
        self.name = "Test Guild"
        self.owner_id = GUILD_OWNER_ID
        self.owner = bot_member
        self.me = bot_member
        self.member_count = 10
        self.members: list[MagicMock] = []
        self.channels: dict[int, Any] = {}
        self.categories: list[Any] = []
        self.roles: list[Any] = []
        self.icon = None
        self.banner = None
        self.verification_level = "low"
        self.premium_tier = 0
        self.premium_subscription_count = 0
        self._members: dict[int, MagicMock] = {}
        self.ban = AsyncMock()
        self.unban = AsyncMock()
        self.bulk_ban = AsyncMock()

    def add_member(self, member: MagicMock) -> MagicMock:
        member.guild = self
        self._members[member.id] = member
        self.members.append(member)
        return member

    def get_member(self, user_id: int) -> MagicMock | None:
        return self._members.get(user_id)

    def get_channel(self, channel_id: int) -> Any:
        return self.channels.get(channel_id)

    def get_channel_or_thread(self, channel_id: int) -> Any:
        return self.channels.get(channel_id)


def make_context(bot: Any, guild: FakeGuild, author: MagicMock) -> SimpleNamespace:
    """Build a stand-in for ``GuildContext``."""
    return SimpleNamespace(
        bot=bot,
        guild=guild,
        author=author,
        channel=SimpleNamespace(
            id=555, mention="<#555>", purge=AsyncMock(return_value=[]), send=AsyncMock()
        ),
        send=AsyncMock(),
        interaction=None,
        invoked_subcommand=None,
        message=AsyncMock(),
    )


_pending_events: set[asyncio.Task[None]] = set()


def run_in_background(coro: Any) -> None:
    """Stand-in for ``bot.dispatch``: run an event handler as a task the tests can await."""
    task = asyncio.ensure_future(coro)
    _pending_events.add(task)
    task.add_done_callback(_pending_events.discard)


async def drain_background_tasks() -> None:
    """Wait for modlog events dispatched by the moderation service to finish."""
    pending = list(_pending_events)
    if pending:
        await asyncio.gather(*pending)


def view_text(view: discord.ui.LayoutView) -> str:
    """Concatenate every text display in a Components V2 layout view."""
    return "\n".join(
        child.content for child in view.walk_children() if isinstance(child, discord.ui.TextDisplay)
    )
