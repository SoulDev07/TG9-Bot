"""Boot the real bot object (without connecting to Discord) and load every extension."""

from __future__ import annotations

from pathlib import Path

import discord
import pytest

from bot import Tg9Bot
from core.config import BotConfig
from core.mentions import SAFE_MENTIONS
from core.version import VERSION

COGS_DIR = Path(__file__).resolve().parent.parent / "cogs"


@pytest.fixture
async def booted_bot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.chdir(COGS_DIR.parent)  # load_cogs resolves ./cogs relative to the working dir
    # The async context manager initializes the client internals; it never connects to Discord.
    async with Tg9Bot(BotConfig(database_path=str(tmp_path / "boot.db"), owners={1})) as bot:
        await bot.db.initialize()
        await bot.load_cogs()
        yield bot
        for extension in list(bot.extensions):
            await bot.unload_extension(extension)


async def test_every_cog_file_loads(booted_bot: Tg9Bot) -> None:
    expected = {p.stem for p in COGS_DIR.glob("*.py") if not p.name.startswith("__")}
    loaded = {name.removeprefix("cogs.") for name in booted_bot.extensions}
    assert loaded == expected


async def test_application_commands_register_with_discord_visibility_rules(
    booted_bot: Tg9Bot,
) -> None:
    tree_commands = {c.name: c for c in booted_bot.tree.get_commands()}
    for name in ("ban", "kick", "timeout", "purge", "warn", "setup", "welcome", "data"):
        assert name in tree_commands, name
        assert tree_commands[name].default_permissions is not None, name
    assert tree_commands["ban"].default_permissions == discord.Permissions(ban_members=True)
    assert tree_commands["info"].default_permissions is None


async def test_command_names_and_aliases_do_not_collide(booted_bot: Tg9Bot) -> None:
    seen: dict[str, str] = {}
    for command in booted_bot.walk_commands():
        for name in (command.qualified_name, *command.aliases):
            assert name not in seen, f"{name!r} defined by both {seen[name]} and {command}"
            seen[name] = str(command)


def test_bot_never_allows_mass_mentions_by_default() -> None:
    bot = Tg9Bot(BotConfig(owners=set()))
    assert bot.allowed_mentions == SAFE_MENTIONS


def test_members_intent_is_enabled_for_welcome_messages() -> None:
    bot = Tg9Bot(BotConfig(owners=set()))
    assert bot.intents.members is True
    assert bot.intents.message_content is True


def test_version_matches_pyproject() -> None:
    import tomllib

    pyproject = tomllib.loads((COGS_DIR.parent / "pyproject.toml").read_text(encoding="utf-8"))
    assert pyproject["project"]["version"] == VERSION
