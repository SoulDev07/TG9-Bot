"""Components V2 case cards and poll construction."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from discord.ext import commands

from core.cards import MAX_REASON_LENGTH, NO_MENTIONS, modlog_case_card
from core.db.models import ModCase
from core.polls import MAX_ANSWER_LENGTH, build_poll, parse_answers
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

    def test_mentions_are_disabled(self) -> None:
        assert NO_MENTIONS.everyone is False
        assert NO_MENTIONS.users is False
        assert NO_MENTIONS.roles is False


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
