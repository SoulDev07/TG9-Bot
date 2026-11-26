"""Build Discord polls from user input."""

from __future__ import annotations

from datetime import timedelta

import discord
from discord.ext import commands

MAX_QUESTION_LENGTH = 300
MAX_ANSWER_LENGTH = 55
MIN_ANSWERS = 2
MAX_ANSWERS = 10
MIN_HOURS = 1
MAX_HOURS = 24 * 32
DEFAULT_ANSWERS = "Yes|No"


def parse_answers(raw: str) -> list[str]:
    """Split a ``|``-separated answer list, validating count and length."""
    answers = [part.strip() for part in raw.split("|") if part.strip()]
    if not MIN_ANSWERS <= len(answers) <= MAX_ANSWERS:
        raise commands.BadArgument(
            f"A poll needs between {MIN_ANSWERS} and {MAX_ANSWERS} answers separated by `|`."
        )
    too_long = [a for a in answers if len(a) > MAX_ANSWER_LENGTH]
    if too_long:
        raise commands.BadArgument(f"Answers are limited to {MAX_ANSWER_LENGTH} characters each.")
    return answers


def build_poll(
    question: str,
    answers: str = DEFAULT_ANSWERS,
    hours: int = 24,
    multiple: bool = False,
) -> discord.Poll:
    """Create a :class:`discord.Poll`, raising ``BadArgument`` for invalid input."""
    question = question.strip()
    if not question:
        raise commands.BadArgument("A poll needs a question.")
    if len(question) > MAX_QUESTION_LENGTH:
        raise commands.BadArgument(
            f"Poll questions are limited to {MAX_QUESTION_LENGTH} characters."
        )
    if not MIN_HOURS <= hours <= MAX_HOURS:
        raise commands.BadArgument(f"Duration must be between {MIN_HOURS} and {MAX_HOURS} hours.")

    poll = discord.Poll(question=question, duration=timedelta(hours=hours), multiple=multiple)
    for text in parse_answers(answers):
        poll.add_answer(text=text)
    return poll
