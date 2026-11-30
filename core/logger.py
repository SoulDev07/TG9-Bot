"""Structured logging configuration: structlog on top of the stdlib ``logging`` pipeline.

Routing structlog through ``ProcessorFormatter`` means discord.py's own stdlib log records and
our structured events share one renderer, and exceptions keep their full tracebacks.
"""

from __future__ import annotations

import logging
import sys

import structlog
from structlog.typing import Processor


def setup_logging(
    log_level: str = "INFO",
    json_logs: bool = False,
) -> structlog.stdlib.BoundLogger:
    """Configure structlog + stdlib logging with colored console or JSON rendering."""

    shared_processors: list[Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
    ]

    structlog.configure(
        processors=[*shared_processors, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    final_processors: list[Processor] = [structlog.stdlib.ProcessorFormatter.remove_processors_meta]
    if json_logs:
        final_processors.append(structlog.processors.dict_tracebacks)
        final_processors.append(structlog.processors.JSONRenderer())
    else:
        final_processors.append(structlog.dev.ConsoleRenderer(colors=True))

    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared_processors,
        processors=final_processors,
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(log_level)

    logging.getLogger("aiosqlite").setLevel(logging.WARNING)

    return get_logger()


def get_logger(*args: str, **initial_values: object) -> structlog.stdlib.BoundLogger:
    """Obtain a structured logger instance with optional bound context."""
    logger: structlog.stdlib.BoundLogger = structlog.get_logger(*args, **initial_values)
    return logger
