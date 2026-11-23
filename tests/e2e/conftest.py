from __future__ import annotations

import asyncio
from pathlib import Path

import discord
import discord.ext.test as dpytest
import pytest
import pytest_asyncio

from bot import Tg9Bot
from core.config import BotConfig


@pytest_asyncio.fixture
async def e2e_bot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(Tg9Bot, "latency", property(lambda self: 0.05))
    config = BotConfig(
        database_path=str(tmp_path / "e2e.db"), owners=set(), statuses=[], prefix="!"
    )
    bot = Tg9Bot(config)
    await bot._async_setup_hook()
    await bot.setup_hook()
    dpytest.configure(bot, guilds=1, text_channels=1, members=3)
    guild = bot.guilds[0]
    bot_role = dpytest.backend.make_role("bot", guild, permissions=discord.Permissions.all().value)
    bot_role.position = 10
    await dpytest.add_role(guild.me, bot_role)
    yield bot
    await dpytest.empty_queue()
    await bot.db.close()


@pytest.fixture
def guild(e2e_bot: Tg9Bot) -> discord.Guild:
    return e2e_bot.guilds[0]


@pytest_asyncio.fixture
async def admin(e2e_bot: Tg9Bot, guild: discord.Guild) -> discord.Member:
    member = guild.members[0]
    e2e_bot.config.owners.add(member.id)
    role = dpytest.backend.make_role("staff", guild, permissions=0)
    role.position = 5
    await dpytest.add_role(member, role)
    return member


@pytest.fixture
def target(guild: discord.Guild) -> discord.Member:
    return guild.members[1]


def last_message() -> discord.Message:
    last = None
    while True:
        try:
            last = dpytest.get_message()
        except asyncio.QueueEmpty:
            break
    assert last is not None, "nothing was sent"
    return last


def last_embed() -> discord.Embed:
    message = last_message()
    assert message.embeds, "no embed was sent"
    return message.embeds[0]


async def say(content: str, member: discord.Member | None = None) -> None:
    if member is None:
        await dpytest.message(content)
    else:
        await dpytest.message(content, member=member)
