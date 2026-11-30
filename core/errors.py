"""Central error classification, reporting (logs + Sentry) and user-facing responses.

Every command path (prefix, hybrid, slash) funnels through the same two handlers so users
always get a reply and every unexpected failure gets a full traceback plus a reference ID.
"""

from __future__ import annotations

import contextlib
import logging
import re
import uuid
from collections.abc import Mapping
from typing import Any

import discord
import sentry_sdk
from discord import app_commands
from discord.ext import commands
from sentry_sdk.integrations.logging import LoggingIntegration

from core import exceptions
from core.embeds import error_embed, warning_embed
from core.logger import get_logger
from core.time import format_duration

logger = get_logger()

_TOKEN_PATTERN = re.compile(r"[\w-]{23,28}\.[\w-]{6,7}\.[\w-]{27,}")
_REDACTED = "[REDACTED]"

_WRAPPERS = (
    commands.CommandInvokeError,
    commands.HybridCommandError,
    app_commands.CommandInvokeError,
)


def unwrap_error(error: BaseException) -> BaseException:
    """Strip discord.py invoke wrappers to reach the underlying exception."""
    while isinstance(error, _WRAPPERS) and isinstance(error.original, BaseException):
        error = error.original
    return error


def _format_perms(perms: list[str]) -> str:
    return ", ".join(f"`{p.replace('_', ' ').title()}`" for p in perms)


def expected_error_embed(error: BaseException) -> discord.Embed | None:
    """Return a user-facing embed for anticipated errors, or None for genuine bugs."""
    match error:
        case exceptions.UserFacingError() as err:
            return error_embed(title=err.title, description=err.user_message)
        case exceptions.HierarchyError():
            return error_embed(title="Hierarchy Violation", description=str(error))
        case exceptions.MissingRoleOrPermission():
            return error_embed(title="Permission Denied", description=str(error))
        case exceptions.UserNotGuildOwner():
            return error_embed(
                title="Server Owner Only",
                description="You must be the server owner to execute this command!",
            )
        case exceptions.UserNotOwner():
            return error_embed(description="You are not the owner of this bot!")
        case exceptions.ModuleDisabled() as err:
            return error_embed(
                title="Module Disabled",
                description=(
                    f"The **{err.module_name.capitalize()}** module is currently disabled "
                    "on this server."
                ),
            )
        case commands.CommandOnCooldown() | app_commands.CommandOnCooldown() as err:
            wait = format_duration(max(1, round(err.retry_after)))
            return warning_embed(
                title="Cooldown!",
                description=f"You can use this command again in {wait}.",
            )
        case commands.MaxConcurrencyReached():
            return warning_embed(
                title="Busy",
                description="This command is already running. Please wait for it to finish.",
            )
        case commands.MissingPermissions() | app_commands.MissingPermissions() as err:
            return error_embed(
                description=(
                    f"You are missing permission {_format_perms(err.missing_permissions)} "
                    "to execute this command!"
                )
            )
        case commands.BotMissingPermissions() | app_commands.BotMissingPermissions() as err:
            return error_embed(
                description=(
                    f"I am missing permission {_format_perms(err.missing_permissions)} "
                    "to execute this command!"
                )
            )
        case commands.NoPrivateMessage() | app_commands.NoPrivateMessage():
            return error_embed(
                title="Server Only",
                description="This command can only be used inside a server.",
            )
        case commands.MissingRequiredArgument() as err:
            return error_embed(
                title="Missing Argument",
                description=f"You need to provide `{err.param.displayed_name or err.param.name}`.",
            )
        case commands.UserInputError() as err:
            return error_embed(title="Invalid Argument", description=str(err))
        case app_commands.TransformerError() as err:
            return error_embed(title="Invalid Argument", description=str(err))
        case discord.Forbidden():
            return error_embed(
                title="Missing Access",
                description=(
                    "Discord refused that action. Make sure my role is above the target's "
                    "highest role and that I have the permissions this command needs."
                ),
            )
        case commands.CheckFailure() | app_commands.CheckFailure():
            return error_embed(
                title="Not Allowed",
                description=str(error) or "You can't use this command here.",
            )
    return None


def unexpected_error_embed(ref: str) -> discord.Embed:
    """Generic embed shown for unexpected failures, carrying the support reference."""
    return error_embed(
        title="Something went wrong",
        description=(
            "An unexpected error occurred while running this command. "
            "It has been logged and will be looked at."
        ),
        footer=f"Reference: {ref}",
    )


def report_error(
    error: BaseException,
    *,
    source: str,
    command: str | None = None,
    user_id: int | None = None,
    guild_id: int | None = None,
    channel_id: int | None = None,
) -> str:
    """Log the error with its traceback, forward it to Sentry and return a reference ID."""
    ref = uuid.uuid4().hex[:8]
    logger.error(
        "unhandled_error",
        ref=ref,
        source=source,
        command=command,
        user_id=user_id,
        guild_id=guild_id,
        channel_id=channel_id,
        exc_info=error,
    )
    if sentry_sdk.is_initialized():
        with sentry_sdk.new_scope() as scope:
            scope.set_tag("error_ref", ref)
            scope.set_tag("source", source)
            if command:
                scope.set_tag("command", command)
            if user_id:
                scope.set_user({"id": str(user_id)})
            scope.set_context("discord", {"guild_id": guild_id, "channel_id": channel_id})
            sentry_sdk.capture_exception(error)
    return ref


async def handle_command_error(ctx: commands.Context[Any], error: Exception) -> None:
    """Respond to a failed prefix/hybrid command; never leaves the user without a reply."""
    actual = unwrap_error(error)
    if isinstance(actual, commands.CommandNotFound):
        return

    embed = expected_error_embed(actual)
    if embed is None:
        ref = report_error(
            actual,
            source="command",
            command=ctx.command.qualified_name if ctx.command else None,
            user_id=ctx.author.id,
            guild_id=ctx.guild.id if ctx.guild else None,
            channel_id=ctx.channel.id,
        )
        embed = unexpected_error_embed(ref)

    with contextlib.suppress(discord.HTTPException):
        await ctx.send(embed=embed, ephemeral=True)


async def handle_app_command_error(
    interaction: discord.Interaction,
    error: BaseException,
) -> None:
    """Respond to a failed slash command, context menu or view callback.

    Always acknowledges the interaction so the user never sees "This interaction failed".
    """
    actual = unwrap_error(error)

    embed = expected_error_embed(actual)
    if embed is None:
        ref = report_error(
            actual,
            source="app_command",
            command=interaction.command.qualified_name if interaction.command else None,
            user_id=interaction.user.id,
            guild_id=interaction.guild_id,
            channel_id=interaction.channel_id,
        )
        embed = unexpected_error_embed(ref)

    with contextlib.suppress(discord.HTTPException):
        if interaction.response.is_done():
            await interaction.followup.send(embed=embed, ephemeral=True)
        else:
            await interaction.response.send_message(embed=embed, ephemeral=True)


def scrub(value: Any, secrets: tuple[str, ...]) -> Any:
    """Recursively redact bot tokens and other secrets from a Sentry event payload."""
    if isinstance(value, str):
        for secret in secrets:
            value = value.replace(secret, _REDACTED)
        return _TOKEN_PATTERN.sub(_REDACTED, value)
    if isinstance(value, Mapping):
        return {key: scrub(item, secrets) for key, item in value.items()}
    if isinstance(value, list):
        return [scrub(item, secrets) for item in value]
    if isinstance(value, tuple):
        return tuple(scrub(item, secrets) for item in value)
    return value


def init_sentry(
    dsn: str | None,
    *,
    release: str,
    environment: str,
    secrets: tuple[str, ...] = (),
) -> bool:
    """Initialize Sentry when a DSN is configured. Returns True when error tracking is active."""
    if not dsn:
        return False

    active_secrets = tuple(s for s in secrets if s)

    def before_send(event: Any, _hint: Any) -> Any:
        return scrub(event, active_secrets)

    sentry_sdk.init(  # type: ignore[call-arg]
        dsn=dsn,
        release=release,
        environment=environment,
        send_default_pii=False,
        # Errors are captured explicitly by report_error; logs only become breadcrumbs so one
        # failure never produces duplicate Sentry events.
        integrations=[LoggingIntegration(level=logging.INFO, event_level=None)],
        before_send=before_send,
    )
    return True
