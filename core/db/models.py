"""Pydantic v2 schemas and data structures for database entities.

Repositories build these straight from rows with ``Model.model_validate(dict(row))``; Pydantic
parses the stored ISO-8601 timestamps and validates enum values.
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class CaseAction(StrEnum):
    """Every kind of moderation case the bot can record."""

    WARN = "warn"
    PARDON = "pardon"
    TIMEOUT = "timeout"
    UNTIMEOUT = "untimeout"
    KICK = "kick"
    BAN = "ban"
    SOFTBAN = "softban"
    TEMPBAN = "tempban"
    HACKBAN = "hackban"
    MASSBAN = "massban"
    UNBAN = "unban"


class EscalationAction(StrEnum):
    """Actions a warning-point threshold may trigger."""

    TIMEOUT = "timeout"
    KICK = "kick"
    BAN = "ban"
    SOFTBAN = "softban"


class RoleType(StrEnum):
    """Kinds of configured guild roles."""

    ADMIN = "admin"
    MOD = "mod"
    SELFROLE = "selfrole"


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")


class GuildSettings(_Model):
    """Configuration settings for a Discord guild."""

    guild_id: int
    prefix: str = "!"
    modlog_channel_id: int | None = None
    auditlog_channel_id: int | None = None
    welcome_channel_id: int | None = None
    welcome_message: str | None = None
    left_at: datetime | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class BlacklistEntry(_Model):
    """Global user blacklist entry."""

    user_id: int
    reason: str = "No reason specified"
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    created_by: int | None = None


class ModCase(_Model):
    """Case-tracked moderation action."""

    id: int
    guild_id: int
    case_number: int
    action: CaseAction
    user_id: int
    moderator_id: int
    reason: str = "Not specified"
    message_id: int | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class WarningReason(_Model):
    """Configured warning reason template with point weight."""

    guild_id: int
    name: str
    points: int = 1
    description: str | None = None


class WarningAction(_Model):
    """Configured escalation rule threshold for accumulated warning points."""

    guild_id: int
    points: int
    action: EscalationAction
    duration_seconds: int | None = None


class WarningSettings(_Model):
    """Guild settings for warning points decay and policy."""

    guild_id: int
    decay_days: int = 30


class WarningRecord(_Model):
    """Individual infraction warning assigned to a guild member."""

    id: int
    guild_id: int
    user_id: int
    moderator_id: int
    reason: str
    points: int = 1
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    expires_at: datetime | None = None
    case_number: int | None = None
    pardoned_at: datetime | None = None
    pardoned_by: int | None = None

    @property
    def is_pardoned(self) -> bool:
        """Whether a moderator has pardoned this warning (it stays on record, worth no points)."""
        return self.pardoned_at is not None

    @property
    def is_expired(self) -> bool:
        """Determine whether the warning points have decayed."""
        if self.expires_at is None:
            return False
        return datetime.now(UTC) >= self.expires_at

    @property
    def is_active(self) -> bool:
        """Whether the warning still counts towards the member's point total."""
        return not self.is_pardoned and not self.is_expired


class ReminderRecord(_Model):
    """Scheduled user or recurring broadcast reminder."""

    id: int
    user_id: int
    guild_id: int | None = None
    channel_id: int | None = None
    message: str
    remind_at: datetime
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    repeat_interval_seconds: int | None = None
