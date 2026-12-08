"""Audit log event registry: single source of truth for passive server event toggles."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class AuditEventSpec:
    """Static description of a toggleable passive audit log event."""

    key: str
    label: str
    description: str
    emoji: str
    default_enabled: bool = True


AUDITLOG_EVENTS: dict[str, AuditEventSpec] = {
    spec.key: spec
    for spec in (
        AuditEventSpec(
            "message_edit",
            "Message Edits",
            "Log edited messages with before and after content",
            "✏️",
        ),
        AuditEventSpec(
            "message_delete",
            "Message Deletes",
            "Log deleted messages and their content",
            "🗑️",
        ),
        AuditEventSpec(
            "message_bulk_delete",
            "Bulk Deletes",
            "Log bulk message purges",
            "🧹",
        ),
        AuditEventSpec(
            "member_join",
            "Member Joins",
            "Log when members join the server",
            "📥",
        ),
        AuditEventSpec(
            "member_leave",
            "Member Leaves",
            "Log when members leave or are removed",
            "📤",
        ),
        AuditEventSpec(
            "nickname_update",
            "Nickname Changes",
            "Log member nickname updates",
            "🏷️",
        ),
        AuditEventSpec(
            "role_change",
            "Role Changes",
            "Log role creations, deletions, edits, and member role updates",
            "🎭",
        ),
        AuditEventSpec(
            "channel_change",
            "Channel Changes",
            "Log channel creations, deletions, and setting updates",
            "📁",
        ),
    )
}
