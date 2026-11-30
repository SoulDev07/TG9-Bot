"""Argument converters shared by hybrid commands.

Use them as ``Annotated[timedelta, Duration]`` / ``Annotated[int, UserID]`` so slash commands
get a validated string option and prefix commands get the same parsing and error messages.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING, Annotated, ClassVar

from discord.ext import commands

from core.time import parse_duration

if TYPE_CHECKING:
    from discord.ext.commands import Context


class DurationConverter(commands.Converter[timedelta]):
    """Parse ``10m`` / ``1h30m`` / ``2d`` style durations within ``minimum``..``maximum``."""

    minimum: ClassVar[timedelta] = timedelta(seconds=1)
    maximum: ClassVar[timedelta | None] = None
    examples: ClassVar[str] = "`30m`, `2h`, `1d`, `1w`"

    async def convert(self, ctx: Context, argument: str) -> timedelta:
        delta = parse_duration(argument)
        if delta is None:
            raise commands.BadArgument(
                f"Could not read `{argument}` as a duration. Examples: {self.examples}."
            )
        if delta < self.minimum:
            raise commands.BadArgument(f"The duration must be at least {_describe(self.minimum)}.")
        if self.maximum is not None and delta > self.maximum:
            raise commands.BadArgument(f"The duration cannot exceed {_describe(self.maximum)}.")
        return delta


def _describe(delta: timedelta) -> str:
    seconds = int(delta.total_seconds())
    for unit, size in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if seconds % size == 0 and seconds >= size:
            count = seconds // size
            return f"{count} {unit}{'s' if count != 1 else ''}"
    return f"{seconds} second{'s' if seconds != 1 else ''}"


class TimeoutDurationConverter(DurationConverter):
    """Discord caps member timeouts at 28 days."""

    maximum = timedelta(days=28)


class ReminderDurationConverter(DurationConverter):
    minimum = timedelta(seconds=10)
    maximum = timedelta(days=365)


class RepeatIntervalConverter(DurationConverter):
    minimum = timedelta(minutes=1)
    maximum = timedelta(days=365)
    examples = "`1h`, `12h`, `1d`, `7d`"


class SlowmodeConverter(commands.Converter[int]):
    """Slowmode delay in seconds: a bare number or a duration, ``0``..``21600`` (6 hours)."""

    maximum: ClassVar[int] = 21600

    async def convert(self, ctx: Context, argument: str) -> int:
        clean = argument.strip().lower()
        if clean.isdigit():
            seconds = int(clean)
        else:
            delta = parse_duration(clean)
            if delta is None:
                raise commands.BadArgument(
                    "Provide seconds as a number (e.g. `30`) or a duration (e.g. `10s`, `5m`, `1h`)."
                )
            seconds = int(delta.total_seconds())
        if not 0 <= seconds <= self.maximum:
            raise commands.BadArgument(
                f"Slowmode delay must be between `0` and `{self.maximum}` seconds (6 hours)."
            )
        return seconds


class SnowflakeConverter(commands.Converter[int]):
    """A raw Discord ID, also accepting ``<@id>`` mentions. Slash options carry it as a string
    because IDs exceed the 53-bit integers Discord allows for number options."""

    async def convert(self, ctx: Context, argument: str) -> int:
        clean = argument.strip().strip("<>@!&#")
        if not clean.isdigit():
            raise commands.BadArgument(f"`{argument}` is not a valid Discord ID.")
        return int(clean)


class SnowflakeListConverter(commands.Converter[list[int]]):
    """Space or comma separated Discord IDs, de-duplicated and order-preserving."""

    async def convert(self, ctx: Context, argument: str) -> list[int]:
        ids = [int(raw) for raw in argument.replace(",", " ").split() if raw.isdigit()]
        if not ids:
            raise commands.BadArgument("No valid numeric user IDs provided.")
        return list(dict.fromkeys(ids))


Duration = Annotated[timedelta, DurationConverter]
TimeoutDuration = Annotated[timedelta, TimeoutDurationConverter]
ReminderDuration = Annotated[timedelta, ReminderDurationConverter]
RepeatInterval = Annotated[timedelta, RepeatIntervalConverter]
Slowmode = Annotated[int, SlowmodeConverter]
Snowflake = Annotated[int, SnowflakeConverter]
SnowflakeList = Annotated[list[int], SnowflakeListConverter]
