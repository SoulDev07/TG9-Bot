"""Components V2 case cards and poll construction."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.ext import commands

from core.cards import MAX_REASON_LENGTH, modlog_case_card
from core.db.models import ModCase
from core.exceptions import UserFacingError
from core.polls import MAX_ANSWER_LENGTH, build_poll, parse_answers
from services.modlog import ModlogService
from tests.helpers import view_text


def make_case(**overrides) -> ModCase:
    fields = {
        "id": 7,
        "guild_id": 1,
        "case_number": 3,
        "action": "ban",
        "user_id": 200,
        "moderator_id": 300,
        "reason": "Rule 4",
        "created_at": datetime(2026, 11, 1, tzinfo=UTC),
    }
    return ModCase(**(fields | overrides))


class TestCaseCard:
    def test_contains_case_details(self) -> None:
        text = view_text(modlog_case_card(make_case()))
        assert "Case #3 · BAN" in text
        assert "User ID: 200" in text
        assert "Moderator ID: 300" in text
        assert "Rule 4" in text
        assert "Case ID 7" in text

    def test_accent_colour_follows_action(self) -> None:
        container = next(iter(modlog_case_card(make_case(action="ban")).children))
        assert container.accent_colour == 0xE02B2B

    def test_long_reasons_are_truncated(self) -> None:
        text = view_text(modlog_case_card(make_case(reason="x" * 5000)))
        assert len(text) < MAX_REASON_LENGTH + 500
        assert "…" in text

    def test_card_is_valid_layout_payload(self) -> None:
        payload = modlog_case_card(make_case()).to_components()
        assert payload[0]["type"] == 17


class TestPollBuilder:
    def test_defaults_to_yes_no_for_a_day(self) -> None:
        poll = build_poll("Ship it?")
        assert poll.question == "Ship it?"
        assert [a.text for a in poll.answers] == ["Yes", "No"]
        assert poll.duration.total_seconds() == 24 * 3600
        assert poll.multiple is False

    def test_custom_answers_duration_and_multiple(self) -> None:
        poll = build_poll("Lunch?", "Pizza | Pasta | Sushi", hours=12, multiple=True)
        assert [a.text for a in poll.answers] == ["Pizza", "Pasta", "Sushi"]
        assert poll.duration.total_seconds() == 12 * 3600
        assert poll.multiple is True

    @pytest.mark.parametrize("raw", ["Only", "", "|", " | "])
    def test_needs_two_answers(self, raw: str) -> None:
        with pytest.raises(commands.BadArgument):
            parse_answers(raw)

    def test_rejects_too_many_answers(self) -> None:
        with pytest.raises(commands.BadArgument):
            parse_answers("|".join(str(n) for n in range(11)))

    def test_rejects_long_answer(self) -> None:
        with pytest.raises(commands.BadArgument):
            parse_answers("ok|" + "x" * (MAX_ANSWER_LENGTH + 1))

    def test_rejects_blank_or_long_question(self) -> None:
        with pytest.raises(commands.BadArgument):
            build_poll("   ")
        with pytest.raises(commands.BadArgument):
            build_poll("x" * 301)

    @pytest.mark.parametrize("hours", [0, 769])
    def test_rejects_out_of_range_duration(self, hours: int) -> None:
        with pytest.raises(commands.BadArgument):
            build_poll("Q?", hours=hours)


class TestModlogService:
    async def test_post_case_and_edit_reason_updates_card(self, bot, guild) -> None:
        channel = MagicMock(spec=discord.TextChannel)
        channel.id = 600
        sent_msg = MagicMock(id=9001)
        fetched_msg = MagicMock(edit=AsyncMock())
        channel.send = AsyncMock(return_value=sent_msg)
        channel.fetch_message = AsyncMock(return_value=fetched_msg)
        guild.channels[600] = channel
        guild.get_channel_or_thread = lambda cid: guild.channels.get(cid)

        await bot.guild_repo.get_or_create(guild.id, default_prefix="!")
        await bot.guild_repo.set_modlog_channel(guild.id, 600)
        case = await bot.case_repo.create_case(guild.id, "ban", 200, 300, "Initial")

        service = ModlogService(bot)
        await service.post_case(guild, case, discord.Object(200), discord.Object(300))
        channel.send.assert_awaited_once()
        stored = await bot.case_repo.get_case(guild.id, case.case_number)
        assert stored is not None
        assert stored.message_id == 9001

        updated = await service.edit_case_reason(guild, case.case_number, "Updated reason")
        assert updated.reason == "Updated reason"
        fetched_msg.edit.assert_awaited_once()

        with pytest.raises(UserFacingError):
            await service.edit_case_reason(guild, 9999, "Nope")
