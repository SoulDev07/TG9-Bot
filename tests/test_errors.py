"""Tests for the central error pipeline: classification, replies, redaction and logging."""

from __future__ import annotations

import inspect
import json
import logging
import re
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
import structlog
from discord import app_commands
from discord.ext import commands

from core import exceptions
from core.errors import (
    expected_error_embed,
    handle_app_command_error,
    handle_command_error,
    init_sentry,
    report_error,
    scrub,
    unwrap_error,
)
from core.logger import get_logger, setup_logging


def _titles(error: BaseException) -> str | None:
    embed = expected_error_embed(error)
    return None if embed is None else (embed.title or embed.description)


class TestClassification:
    @pytest.mark.parametrize(
        ("error", "expected"),
        [
            (exceptions.HierarchyError("nope"), "Hierarchy Violation"),
            (exceptions.MissingRoleOrPermission("mod", ["kick_members"]), "Permission Denied"),
            (exceptions.UserNotGuildOwner(), "Server Owner Only"),
            (exceptions.ModuleDisabled("fun"), "Module Disabled"),
            (commands.NoPrivateMessage(), "Server Only"),
            (commands.BadArgument("bad"), "Invalid Argument"),
            (discord.Forbidden(MagicMock(status=403, reason="x"), "no"), "Missing Access"),
        ],
    )
    def test_expected_errors_get_friendly_embeds(self, error, expected) -> None:
        assert _titles(error) == expected

    def test_user_facing_error_renders_error_embed(self) -> None:
        embed = expected_error_embed(exceptions.UserFacingError("Nope.", title="Denied"))
        assert embed is not None
        assert (embed.title, embed.description) == ("Denied", "Nope.")


    def test_unexpected_errors_are_not_classified(self) -> None:
        assert expected_error_embed(ValueError("bug")) is None
        assert expected_error_embed(KeyError("bug")) is None

    def test_missing_argument_names_the_parameter(self) -> None:
        param = commands.Parameter("member", inspect.Parameter.POSITIONAL_OR_KEYWORD)
        embed = expected_error_embed(commands.MissingRequiredArgument(param))
        assert embed is not None
        assert "member" in (embed.description or "")

    def test_permissions_are_listed_readably(self) -> None:
        embed = expected_error_embed(commands.MissingPermissions(["ban_members"]))
        assert embed is not None
        assert "Ban Members" in (embed.description or "")

    def test_cooldown_is_a_warning_for_both_command_types(self) -> None:
        prefix_error = commands.CommandOnCooldown(MagicMock(), 5.2, commands.BucketType.user)
        slash_error = app_commands.CommandOnCooldown(MagicMock(), 5.2)
        for error in (prefix_error, slash_error):
            embed = expected_error_embed(error)
            assert embed is not None
            assert embed.title == "Cooldown!"
            assert "5 seconds" in (embed.description or "")

    def test_wrappers_are_unwrapped(self) -> None:
        inner = exceptions.HierarchyError("x")
        wrapped = commands.CommandInvokeError(inner)
        assert unwrap_error(wrapped) is inner
        assert unwrap_error(app_commands.CommandInvokeError(MagicMock(), inner)) is inner  # type: ignore[arg-type]


class TestReplies:
    @staticmethod
    def _ctx() -> MagicMock:
        ctx = MagicMock()
        ctx.send = AsyncMock()
        ctx.command.qualified_name = "ban"
        ctx.author.id = 7
        ctx.guild.id = 8
        ctx.channel.id = 9
        return ctx

    async def test_unexpected_command_error_replies_with_a_reference(self) -> None:
        ctx = self._ctx()
        await handle_command_error(ctx, commands.CommandInvokeError(ValueError("boom")))

        ctx.send.assert_awaited_once()
        embed = ctx.send.await_args.kwargs["embed"]
        assert embed.title == "Something went wrong"
        assert re.fullmatch(r"Reference: [0-9a-f]{8}", embed.footer.text)
        assert "boom" not in (embed.description or "")

    async def test_expected_command_error_replies_without_reporting(self) -> None:
        ctx = self._ctx()
        await handle_command_error(ctx, exceptions.HierarchyError("outranked"))
        embed = ctx.send.await_args.kwargs["embed"]
        assert embed.title == "Hierarchy Violation"

    async def test_unknown_command_stays_silent(self) -> None:
        ctx = self._ctx()
        await handle_command_error(ctx, commands.CommandNotFound("nope"))
        ctx.send.assert_not_awaited()

    async def test_reply_failure_never_raises(self) -> None:
        ctx = self._ctx()
        ctx.send.side_effect = discord.HTTPException(MagicMock(status=500), "x")
        await handle_command_error(ctx, ValueError("boom"))

    @staticmethod
    def _interaction(done: bool) -> MagicMock:
        interaction = MagicMock()
        interaction.command.qualified_name = "warn"
        interaction.user.id = 7
        interaction.guild_id = 8
        interaction.channel_id = 9
        interaction.response.is_done.return_value = done
        interaction.response.send_message = AsyncMock()
        interaction.followup.send = AsyncMock()
        return interaction

    async def test_slash_error_before_response_uses_send_message(self) -> None:
        interaction = self._interaction(done=False)
        await handle_app_command_error(
            interaction, app_commands.CommandInvokeError(MagicMock(), ValueError("x"))
        )  # type: ignore[arg-type]
        interaction.response.send_message.assert_awaited_once()
        assert interaction.response.send_message.await_args.kwargs["ephemeral"] is True
        interaction.followup.send.assert_not_awaited()

    async def test_slash_error_after_defer_uses_followup(self) -> None:
        interaction = self._interaction(done=True)
        await handle_app_command_error(
            interaction, app_commands.CommandInvokeError(MagicMock(), ValueError("x"))
        )  # type: ignore[arg-type]
        interaction.followup.send.assert_awaited_once()
        interaction.response.send_message.assert_not_awaited()


class TestReporting:
    def test_report_error_returns_short_unique_references(self) -> None:
        refs = {report_error(ValueError("x"), source="test") for _ in range(20)}
        assert len(refs) == 20
        assert all(re.fullmatch(r"[0-9a-f]{8}", ref) for ref in refs)

    def test_sentry_is_disabled_without_a_dsn(self) -> None:
        assert init_sentry(None, release="1", environment="test") is False
        assert init_sentry("", release="1", environment="test") is False


class TestScrubbing:
    TOKEN = "MTIzNDU2Nzg5MDEyMzQ1Njc4.GabcDE.abcdefghijklmnopqrstuvwxyz0"

    def test_known_secret_and_token_shapes_are_redacted(self) -> None:
        event = {
            "message": f"login with {self.TOKEN} failed",
            "extra": {"nested": [f"x{self.TOKEN}", ("mysecret",)]},
            "number": 5,
        }
        cleaned = scrub(event, ("mysecret",))
        flat = json.dumps(cleaned)
        assert self.TOKEN not in flat
        assert "mysecret" not in flat
        assert cleaned["number"] == 5


@pytest.fixture
def clean_logging():
    """Restore global logging/structlog state after a test reconfigures it."""
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    yield
    root.handlers, root.level = handlers, level
    structlog.reset_defaults()


class TestLogging:
    def test_exceptions_keep_their_traceback_in_json_logs(self, capsys, clean_logging) -> None:
        setup_logging("INFO", json_logs=True)
        try:
            1 / 0  # noqa: B018
        except ZeroDivisionError as exc:
            report_error(exc, source="test", command="boom")

        line = [ln for ln in capsys.readouterr().out.splitlines() if "unhandled_error" in ln][-1]
        record = json.loads(line)
        assert record["event"] == "unhandled_error"
        assert record["command"] == "boom"
        assert "ZeroDivisionError" in json.dumps(record["exception"])

    def test_stdlib_records_from_discord_share_the_pipeline(self, capsys, clean_logging) -> None:
        setup_logging("INFO", json_logs=True)
        logging.getLogger("discord.gateway").warning("shard reconnecting")

        record = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert record["event"] == "shard reconnecting"
        assert record["level"] == "warning"
        assert record["logger"] == "discord.gateway"

    def test_log_level_is_respected(self, capsys, clean_logging) -> None:
        setup_logging("WARNING", json_logs=True)
        get_logger("t").info("quiet")
        assert "quiet" not in capsys.readouterr().out
