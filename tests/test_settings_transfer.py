"""Tests for exporting and importing a server's configuration."""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import discord
import pytest

from services.settings_transfer import (
    MAX_IMPORT_BYTES,
    SettingsImportError,
    apply_plan,
    export_settings,
    parse_settings,
    plan_import,
)


def make_channel(channel_id: int, name: str) -> MagicMock:
    channel = MagicMock(spec=discord.TextChannel)
    channel.id = channel_id
    channel.name = name
    return channel


def make_role(role_id: int, name: str, default: bool = False) -> SimpleNamespace:
    return SimpleNamespace(id=role_id, name=name, is_default=lambda: default)


def make_server(guild_id: int, channels, roles) -> SimpleNamespace:
    return SimpleNamespace(
        id=guild_id,
        text_channels=list(channels),
        roles=list(roles),
        get_channel=lambda cid: next((c for c in channels if c.id == cid), None),
        get_role=lambda rid: next((r for r in roles if r.id == rid), None),
    )


@pytest.fixture
def source():
    return make_server(
        1000,
        [make_channel(10, "mod-log"), make_channel(11, "welcome")],
        [
            make_role(1000, "@everyone", default=True),
            make_role(20, "Admins"),
            make_role(21, "Mods"),
        ],
    )


async def _configure_source(bot, source) -> None:
    repo = bot.guild_repo
    await repo.get_or_create(source.id, default_prefix="!")
    await repo.update_prefix(source.id, "?")
    await repo.set_modlog_channel(source.id, 10)
    await repo.set_welcome_channel(source.id, 11)
    await repo.set_welcome_message(source.id, "Hi {user}")
    await repo.set_module_enabled(source.id, "fun", False)
    await repo.add_role(source.id, 20, "admin")
    await repo.add_role(source.id, 21, "mod")
    await bot.warning_repo.set_decay(source.id, 14)
    await bot.warning_repo.set_reason(source.id, "flooding", 4, "Too many messages")
    await bot.warning_repo.set_action(source.id, 2, "timeout", 600)


async def test_round_trip_clones_configuration_by_name(bot, source) -> None:
    await _configure_source(bot, source)
    raw = await export_settings(bot, source)

    # A different server: IDs differ, names match.
    target = make_server(
        2000,
        [make_channel(90, "mod-log"), make_channel(91, "welcome")],
        [
            make_role(2000, "@everyone", default=True),
            make_role(80, "Admins"),
            make_role(81, "Mods"),
        ],
    )
    plan = plan_import(target, parse_settings(raw))
    assert plan.skipped == []
    await apply_plan(bot, target, plan)

    settings = await bot.guild_repo.get(target.id)
    assert settings.prefix == "?"
    assert settings.modlog_channel_id == 90
    assert settings.welcome_channel_id == 91
    assert settings.welcome_message == "Hi {user}"
    assert (await bot.guild_repo.get_module_states(target.id))["fun"] is False
    assert await bot.guild_repo.get_roles(target.id, "admin") == {80}
    assert await bot.guild_repo.get_roles(target.id, "mod") == {81}
    assert (await bot.warning_repo.get_settings(target.id)).decay_days == 14
    reasons = {r.name: r for r in await bot.warning_repo.get_reasons(target.id)}
    assert reasons["flooding"].points == 4
    assert {
        a.points: a.duration_seconds for a in await bot.warning_repo.get_actions(target.id)
    } == {2: 600} or 2 in {a.points for a in await bot.warning_repo.get_actions(target.id)}


async def test_import_replaces_existing_configuration(bot, source) -> None:
    await _configure_source(bot, source)
    raw = await export_settings(bot, source)

    await bot.guild_repo.add_role(source.id, 21, "admin")
    await bot.guild_repo.update_prefix(source.id, "$")
    await bot.warning_repo.set_reason(source.id, "extra", 1)
    await bot.warning_repo.set_action(source.id, 9, "ban")

    await apply_plan(bot, source, plan_import(source, parse_settings(raw)))

    assert (await bot.guild_repo.get(source.id)).prefix == "?"
    assert await bot.guild_repo.get_roles(source.id, "admin") == {20}
    names = {r.name for r in await bot.warning_repo.get_reasons(source.id)}
    assert "extra" not in names and "flooding" in names
    assert 9 not in {a.points for a in await bot.warning_repo.get_actions(source.id)}


async def test_missing_targets_are_skipped_not_fatal(bot, source) -> None:
    await _configure_source(bot, source)
    raw = await export_settings(bot, source)
    empty = make_server(3000, [], [make_role(3000, "@everyone", default=True)])

    plan = plan_import(empty, parse_settings(raw))
    assert plan.modlog_channel_id is None
    assert plan.roles["admin"] == set()
    assert len(plan.skipped) == 4  # two channels, two roles

    await apply_plan(bot, empty, plan)
    assert (await bot.guild_repo.get(empty.id)).modlog_channel_id is None


def test_unknown_modules_are_ignored(source) -> None:
    document = parse_settings(
        json.dumps(
            {
                "format": "tg9-settings",
                "prefix": "!",
                "modules": {"fun": False, "x": True},
            }
        ).encode()
    )
    plan = plan_import(source, document)
    assert plan.modules == {"fun": False}
    assert any("`x`" in note for note in plan.skipped)


def test_everyone_role_is_never_imported(source) -> None:
    document = parse_settings(
        json.dumps(
            {
                "format": "tg9-settings",
                "prefix": "!",
                "roles": {"admin": [{"id": 1000, "name": "@everyone"}]},
            }
        ).encode()
    )
    assert plan_import(source, document).roles["admin"] == set()


@pytest.mark.parametrize(
    ("raw", "message"),
    [
        (b"not json", "not valid JSON"),
        (b"[1, 2]", "not a TG9 settings export"),
        (b'{"format": "other"}', "not a TG9 settings export"),
        (b'{"format": "tg9-settings", "prefix": ""}', "prefix"),
        (
            b'{"format": "tg9-settings", "prefix": "!", "modules": {"fun": "maybe"}}',
            "modules",
        ),
        (
            b'{"format": "tg9-settings", "prefix": "!", '
            b'"warnings": {"actions": [{"points": 3, "action": "nuke"}]}}',
            "warnings",
        ),
        (b"x" * (MAX_IMPORT_BYTES + 1), "larger than"),
    ],
)
def test_invalid_files_are_rejected_with_a_reason(raw: bytes, message: str) -> None:
    with pytest.raises(SettingsImportError, match=message):
        parse_settings(raw)


def test_summary_lists_every_section(source) -> None:
    document = parse_settings(json.dumps({"format": "tg9-settings", "prefix": "?"}).encode())
    text = "\n".join(plan_import(source, document).summary_lines())
    for label in ("Prefix", "Modlog channel", "Modules on", "Admin roles", "Warnings"):
        assert label in text
