"""Shared pytest fixtures."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import discord
import pytest

from core.config import BotConfig
from core.db import (
    BlacklistRepository,
    CaseRepository,
    DatabaseManager,
    GuildRepository,
    ReminderRepository,
    TempBanRepository,
    WarningRepository,
)
from tests.helpers import BOT_ID, MODERATOR_ID, FakeGuild, make_context, make_member


@pytest.fixture
async def db(tmp_path: Path):
    """An initialized, migrated database in a temp directory."""
    manager = DatabaseManager(db_path=str(tmp_path / "test.db"), reader_pool_size=2)
    await manager.initialize()
    yield manager
    await manager.close()


@pytest.fixture
def bot(db: DatabaseManager) -> SimpleNamespace:
    """A bot double wired to real repositories on the temp database."""
    return SimpleNamespace(
        config=BotConfig(owners=set()),
        user=SimpleNamespace(id=BOT_ID),
        db=db,
        guild_repo=GuildRepository(db),
        blacklist_repo=BlacklistRepository(db),
        case_repo=CaseRepository(db),
        tempban_repo=TempBanRepository(db),
        warning_repo=WarningRepository(db),
        reminder_repo=ReminderRepository(db),
        fetch_user=AsyncMock(side_effect=discord.NotFound(AsyncMock(status=404), "unknown")),
    )


@pytest.fixture
def guild() -> FakeGuild:
    """A guild where the bot outranks (position 100) a moderator (50) and a target (10)."""
    return FakeGuild(make_member(BOT_ID, position=100))


@pytest.fixture
def moderator(guild: FakeGuild):
    return guild.add_member(make_member(MODERATOR_ID, position=50))


@pytest.fixture
def ctx(bot: SimpleNamespace, guild: FakeGuild, moderator):
    return make_context(bot, guild, moderator)
