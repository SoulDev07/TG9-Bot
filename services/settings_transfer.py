"""Export a server's configuration to JSON and apply one back (backup or clone a server)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

import discord
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core.auditlog import AUDITLOG_EVENTS
from core.modules import MODULES
from core.version import VERSION

if TYPE_CHECKING:
    from bot import Tg9Bot

FORMAT_NAME = "tg9-settings"
MAX_IMPORT_BYTES = 100_000
MAX_PREFIX_LENGTH = 10
MAX_WELCOME_LENGTH = 1000
ROLE_TYPES = ("admin", "mod", "selfrole")
ESCALATION_ACTIONS = Literal["timeout", "kick", "ban", "softban"]


class SettingsImportError(ValueError):
    """The uploaded file is not a usable TG9 settings export."""


class Ref(BaseModel):
    """A channel or role: the ID in the source server plus its name, used when cloning."""

    model_config = ConfigDict(extra="ignore")

    id: int
    name: str = ""


class ReasonDoc(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str = Field(min_length=1, max_length=64)
    points: int = Field(default=1, ge=1, le=1000)
    description: str | None = Field(default=None, max_length=200)


class ActionDoc(BaseModel):
    model_config = ConfigDict(extra="ignore")

    points: int = Field(ge=1, le=1000)
    action: ESCALATION_ACTIONS
    duration_seconds: int | None = Field(default=None, ge=1, le=28 * 86400)


class WarningsDoc(BaseModel):
    model_config = ConfigDict(extra="ignore")

    decay_days: int = Field(default=30, ge=0, le=3650)
    reasons: list[ReasonDoc] = Field(default_factory=list, max_length=50)
    actions: list[ActionDoc] = Field(default_factory=list, max_length=20)


class SettingsDocument(BaseModel):
    """The on-disk export format."""

    model_config = ConfigDict(extra="ignore")

    format: Literal["tg9-settings"] = "tg9-settings"
    exported_at: datetime | None = None
    bot_version: str = ""
    prefix: str = Field(min_length=1, max_length=MAX_PREFIX_LENGTH)
    modlog_channel: Ref | None = None
    auditlog_channel: Ref | None = None
    welcome_channel: Ref | None = None
    welcome_message: str | None = Field(default=None, max_length=MAX_WELCOME_LENGTH)
    modules: dict[str, bool] = Field(default_factory=dict)
    auditlog_events: dict[str, bool] = Field(default_factory=dict)
    roles: dict[str, list[Ref]] = Field(default_factory=dict)
    warnings: WarningsDoc = Field(default_factory=WarningsDoc)


@dataclass(slots=True)
class ImportPlan:
    """Everything an import would change, resolved against the target server."""

    prefix: str
    modlog_channel_id: int | None
    auditlog_channel_id: int | None
    welcome_channel_id: int | None
    welcome_message: str | None
    modules: dict[str, bool]
    auditlog_events: dict[str, bool]
    roles: dict[str, set[int]]
    warnings: WarningsDoc
    skipped: list[str] = field(default_factory=list)

    def summary_lines(self) -> list[str]:
        """Human-readable preview of what will be applied."""
        enabled = sorted(name for name, on in self.modules.items() if on)
        disabled = sorted(name for name, on in self.modules.items() if not on)
        lines = [
            f"**Prefix:** `{self.prefix}`",
            f"**Modlog channel:** {_channel(self.modlog_channel_id)}",
            f"**Audit log channel:** {_channel(self.auditlog_channel_id)}",
            f"**Welcome channel:** {_channel(self.welcome_channel_id)}",
            f"**Welcome message:** {'custom' if self.welcome_message else 'default'}",
            f"**Modules on:** {', '.join(enabled) or 'none'}",
            f"**Modules off:** {', '.join(disabled) or 'none'}",
        ]
        for role_type in ROLE_TYPES:
            ids = self.roles.get(role_type, set())
            mentions = " ".join(f"<@&{rid}>" for rid in sorted(ids)) or "none"
            lines.append(f"**{role_type.title()} roles:** {mentions}")
        lines.append(
            f"**Warnings:** decay {self.warnings.decay_days}d, "
            f"{len(self.warnings.reasons)} reasons, {len(self.warnings.actions)} escalations"
        )
        return lines


def _channel(channel_id: int | None) -> str:
    return f"<#{channel_id}>" if channel_id else "none"


async def export_settings(bot: Tg9Bot, guild: discord.Guild) -> bytes:
    """Serialise the server's configuration as UTF-8 JSON."""
    settings = await bot.guild_repo.get_or_create(guild.id, default_prefix=bot.config.prefix)
    modules = await bot.guild_repo.get_module_states(guild.id)
    auditlog_events = await bot.guild_repo.get_auditlog_events(guild.id)
    role_ids = await bot.guild_repo.get_all_roles(guild.id)
    decay = await bot.warning_repo.get_settings(guild.id)
    reasons = await bot.warning_repo.get_reasons(guild.id)
    actions = await bot.warning_repo.get_actions(guild.id)

    def ref(kind: str, target_id: int | None) -> Ref | None:
        if target_id is None:
            return None
        found = guild.get_channel(target_id) if kind == "channel" else guild.get_role(target_id)
        return Ref(id=target_id, name=found.name if found else "")

    roles = {
        role_type: [
            r
            for rid in sorted(role_ids.get(role_type, set()))
            if (r := ref("role", rid)) is not None
        ]
        for role_type in ROLE_TYPES
    }
    document = SettingsDocument(
        exported_at=datetime.now(UTC),
        bot_version=VERSION,
        prefix=settings.prefix,
        modlog_channel=ref("channel", settings.modlog_channel_id),
        auditlog_channel=ref("channel", settings.auditlog_channel_id),
        welcome_channel=ref("channel", settings.welcome_channel_id),
        welcome_message=settings.welcome_message,
        modules=modules,
        auditlog_events=auditlog_events,
        roles=roles,
        warnings=WarningsDoc(
            decay_days=decay.decay_days,
            reasons=[
                ReasonDoc(name=r.name, points=r.points, description=r.description) for r in reasons
            ],
            actions=[
                ActionDoc.model_validate(
                    a.model_dump(include={"points", "action", "duration_seconds"})
                )
                for a in actions
            ],
        ),
    )
    return (document.model_dump_json(indent=2) + "\n").encode()


def parse_settings(raw: bytes) -> SettingsDocument:
    """Validate an uploaded export, raising :class:`SettingsImportError` with a clear reason."""
    if len(raw) > MAX_IMPORT_BYTES:
        raise SettingsImportError(f"The file is larger than {MAX_IMPORT_BYTES // 1000} KB.")
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SettingsImportError("The file is not valid JSON.") from exc
    if not isinstance(data, dict) or data.get("format") != FORMAT_NAME:
        raise SettingsImportError("This is not a TG9 settings export.")
    try:
        return SettingsDocument.model_validate(data)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first["loc"])
        raise SettingsImportError(f"Invalid value at `{where}`: {first['msg']}.") from exc


def _resolve_channel(
    guild: discord.Guild, ref: Ref | None, label: str, skipped: list[str]
) -> int | None:
    """Find the channel in ``guild``: same ID first, otherwise a unique text channel by name."""
    if ref is None:
        return None
    channel = guild.get_channel(ref.id)
    if isinstance(channel, discord.TextChannel):
        return channel.id
    matches = [c for c in guild.text_channels if ref.name and c.name == ref.name]
    if len(matches) == 1:
        return matches[0].id
    skipped.append(f"{label} channel #{ref.name or ref.id} was not found here")
    return None


def _resolve_role(guild: discord.Guild, ref: Ref, role_type: str, skipped: list[str]) -> int | None:
    role = guild.get_role(ref.id)
    if role is None:
        matches = [r for r in guild.roles if ref.name and r.name == ref.name]
        role = matches[0] if len(matches) == 1 else None
    if role is None or role.is_default():
        skipped.append(f"{role_type} role @{ref.name or ref.id} was not found here")
        return None
    return role.id


def plan_import(guild: discord.Guild, document: SettingsDocument) -> ImportPlan:
    """Resolve an export against ``guild`` without changing anything."""
    skipped: list[str] = []
    modules = {name: on for name, on in document.modules.items() if name in MODULES}
    skipped.extend(
        f"unknown module `{name}` ignored" for name in document.modules if name not in MODULES
    )

    roles: dict[str, set[int]] = {}
    for role_type in ROLE_TYPES:
        resolved = {
            rid
            for ref in document.roles.get(role_type, [])
            if (rid := _resolve_role(guild, ref, role_type, skipped)) is not None
        }
        roles[role_type] = resolved

    auditlog_events = {
        key: on for key, on in document.auditlog_events.items() if key in AUDITLOG_EVENTS
    }
    return ImportPlan(
        prefix=document.prefix.strip(),
        modlog_channel_id=_resolve_channel(guild, document.modlog_channel, "modlog", skipped),
        auditlog_channel_id=_resolve_channel(guild, document.auditlog_channel, "auditlog", skipped),
        welcome_channel_id=_resolve_channel(guild, document.welcome_channel, "welcome", skipped),
        welcome_message=document.welcome_message,
        modules=modules,
        auditlog_events=auditlog_events,
        roles=roles,
        warnings=document.warnings,
        skipped=skipped,
    )


async def apply_plan(bot: Tg9Bot, guild: discord.Guild, plan: ImportPlan) -> None:
    """Overwrite the server's configuration with ``plan`` in a single transaction."""
    guilds = bot.guild_repo
    warnings = bot.warning_repo

    async with bot.db.write():
        await guilds.get_or_create(guild.id, default_prefix=bot.config.prefix)
        await guilds.update_prefix(guild.id, plan.prefix)
        await guilds.set_modlog_channel(guild.id, plan.modlog_channel_id)
        await guilds.set_auditlog_channel(guild.id, plan.auditlog_channel_id)
        await guilds.set_welcome_channel(guild.id, plan.welcome_channel_id)
        await guilds.set_welcome_message(guild.id, plan.welcome_message)
        for name, enabled in plan.modules.items():
            await guilds.set_module_enabled(guild.id, name, enabled)
        if plan.auditlog_events:
            await guilds.set_all_auditlog_events(guild.id, plan.auditlog_events)

        current = await guilds.get_all_roles(guild.id)
        for role_type in ROLE_TYPES:
            wanted = plan.roles.get(role_type, set())
            for role_id in current.get(role_type, set()) - wanted:
                await guilds.remove_role(guild.id, role_id, role_type)
            for role_id in wanted - current.get(role_type, set()):
                await guilds.add_role(guild.id, role_id, role_type)

        await warnings.set_decay(guild.id, plan.warnings.decay_days)
        wanted_reasons = {r.name.strip().lower() for r in plan.warnings.reasons}
        for existing_reason in await warnings.get_reasons(guild.id):
            if existing_reason.name.lower() not in wanted_reasons:
                await warnings.delete_reason(guild.id, existing_reason.name)
        for reason in plan.warnings.reasons:
            await warnings.set_reason(guild.id, reason.name, reason.points, reason.description)

        wanted_points = {a.points for a in plan.warnings.actions}
        for existing_action in await warnings.get_actions(guild.id):
            if existing_action.points not in wanted_points:
                await warnings.delete_action(guild.id, existing_action.points)
        for action in plan.warnings.actions:
            duration = (action.duration_seconds or 3600) if action.action == "timeout" else None
            await warnings.set_action(guild.id, action.points, action.action, duration)
