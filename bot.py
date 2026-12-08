"""Tg9 Discord Bot - Main Entry Point."""

from __future__ import annotations

import asyncio
import contextlib
import os
import platform
import random
import sys
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import discord
from discord.ext import commands, tasks
from discord.ext.commands import Context

from core.config import BotConfig
from core.db import (
    BlacklistRepository,
    CaseRepository,
    DatabaseManager,
    GuildRepository,
    ReminderRepository,
    StatusRepository,
    TempBanRepository,
    WarningRepository,
)
from core.errors import handle_command_error, init_sentry, report_error
from core.logger import get_logger, setup_logging
from core.mentions import SAFE_MENTIONS
from core.prefix import dynamic_prefix_resolver
from core.tree import BotCommandTree
from core.version import VERSION
from services.auditlog import AuditLogService
from services.moderation import ModerationService
from services.modlog import ModlogService
from views.onboarding import GuildOnboardingView, build_onboarding_embed

if TYPE_CHECKING:
    from discord import app_commands

logger = get_logger()

intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.typing = False
intents.voice_states = False


class Tg9Bot(commands.Bot):
    """Core Tg9 Bot instance managing cogs and lifecycle events."""

    def __init__(self, bot_config: BotConfig) -> None:
        member_cache_flags = discord.MemberCacheFlags.from_intents(intents)
        member_cache_flags.voice = False

        super().__init__(
            command_prefix=dynamic_prefix_resolver,
            intents=intents,
            help_command=None,
            tree_cls=BotCommandTree,
            chunk_guilds_at_startup=False,
            member_cache_flags=member_cache_flags,
            max_messages=500,
            allowed_mentions=SAFE_MENTIONS,
        )
        self.config = bot_config
        self.start_time = datetime.now(UTC)

        self.db = DatabaseManager(db_path=bot_config.database_path)
        self.guild_repo = GuildRepository(self.db)
        self.blacklist_repo = BlacklistRepository(self.db)
        self.case_repo = CaseRepository(self.db)
        self.tempban_repo = TempBanRepository(self.db)
        self.warning_repo = WarningRepository(self.db)
        self.reminder_repo = ReminderRepository(self.db)
        self.status_repo = StatusRepository(self.db)

        self.modlog = ModlogService(self)
        self.auditlog = AuditLogService(self)
        self.moderation = ModerationService(self)

    async def load_cogs(self) -> None:
        """Load all extension modules from the cogs directory."""
        cogs_dir = os.path.join(".", "cogs")
        is_dir = await asyncio.to_thread(os.path.isdir, cogs_dir)
        if not is_dir:
            logger.warning("cogs_directory_missing", path=cogs_dir)
            return

        files = await asyncio.to_thread(os.listdir, cogs_dir)
        for file in sorted(files):
            if file.endswith(".py") and not file.startswith("__"):
                extension = file[:-3]
                try:
                    await self.load_extension(f"cogs.{extension}")
                    logger.info("extension_loaded", extension=extension)
                except Exception as exc:
                    logger.error("extension_load_failed", extension=extension, exc_info=exc)

    @tasks.loop(minutes=60.0)
    async def status_task(self) -> None:
        """Rotate the bot presence based on configured statuses."""
        statuses = await self.status_repo.get_all()
        if statuses:
            status = random.choice(statuses)
            await self.change_presence(
                status=discord.Status.idle,
                activity=discord.Game(status),
            )

    @status_task.before_loop
    async def before_status_task(self) -> None:
        await self.wait_until_ready()

    async def setup_hook(self) -> None:
        """Initialize database schema, warm caches, and load cogs before connecting."""
        logger.info(
            "bot_starting",
            version=VERSION,
            discord_version=discord.__version__,
            python_version=platform.python_version(),
            system=f"{platform.system()} {platform.release()}",
        )

        await self.db.initialize()
        await self.status_repo.seed(self.config.statuses)
        await self.blacklist_repo.warm_cache()
        self.add_view(GuildOnboardingView())
        await self.load_cogs()

        if not self.status_task.is_running():
            self.status_task.start()

    async def close(self) -> None:
        """Gracefully terminate background tasks, database connections, and bot."""
        if self.status_task.is_running():
            self.status_task.cancel()
        await self.db.close()
        await super().close()

    async def purge_guild_data(self, guild_id: int) -> None:
        """Permanently delete everything stored for a guild and drop its caches."""
        await self.guild_repo.delete_guild_data(guild_id)
        await self.warning_repo.invalidate_guild(guild_id)
        logger.info("guild_data_deleted", guild_id=guild_id)

    async def on_guild_join(self, guild: discord.Guild) -> None:
        """Provision default settings and post an onboarding card when joining a server."""
        settings = await self.guild_repo.get_or_create(
            guild.id,
            default_prefix=self.config.prefix,
        )
        await self.guild_repo.mark_rejoined(guild.id)
        logger.info(
            "guild_joined",
            guild_name=guild.name,
            guild_id=guild.id,
            member_count=guild.member_count,
            prefix=settings.prefix,
        )

        channel = guild.system_channel
        if isinstance(channel, discord.TextChannel):
            perms = channel.permissions_for(guild.me)
            if perms.send_messages and perms.embed_links:
                with contextlib.suppress(discord.HTTPException):
                    await channel.send(
                        embed=build_onboarding_embed(guild, settings.prefix),
                        view=GuildOnboardingView(),
                    )

    async def on_guild_remove(self, guild: discord.Guild) -> None:
        """Start the data-retention clock when the bot leaves a guild."""
        await self.guild_repo.mark_left(guild.id)
        logger.info(
            "guild_removed",
            guild_name=guild.name,
            guild_id=guild.id,
            retention_days=self.config.data_retention_days,
        )

    async def on_message(self, message: discord.Message) -> None:
        if message.author == self.user or message.author.bot:
            return

        if await self.blacklist_repo.is_blacklisted(message.author.id):
            return

        await self.process_commands(message)

    async def on_command_completion(self, ctx: Context) -> None:
        """Audit log successful prefix and hybrid command executions."""
        if not ctx.command:
            return

        logger.info(
            "command_executed",
            command=ctx.command.qualified_name,
            guild=ctx.guild.name if ctx.guild else "DM",
            guild_id=ctx.guild.id if ctx.guild else None,
            channel_id=ctx.channel.id,
            author=str(ctx.author),
            author_id=ctx.author.id,
        )

    async def on_app_command_completion(
        self,
        interaction: discord.Interaction,
        command: app_commands.Command | app_commands.ContextMenu,
    ) -> None:
        """Audit log successful slash command executions."""
        logger.info(
            "app_command_executed",
            command=command.qualified_name,
            guild=interaction.guild.name if interaction.guild else "DM",
            guild_id=interaction.guild_id,
            channel_id=interaction.channel_id,
            user=str(interaction.user),
            user_id=interaction.user.id,
        )

    async def on_command_error(self, ctx: Context, error: commands.CommandError) -> None:
        """Centralized error handling for prefix and hybrid commands."""
        await handle_command_error(ctx, error)

    async def on_error(self, event_method: str, /, *args: Any, **kwargs: Any) -> None:
        """Report exceptions raised inside event listeners (these have no user to notify)."""
        error = sys.exc_info()[1]
        if error is not None:
            report_error(error, source="event", command=event_method)


async def main() -> None:
    """Application entrypoint managing lifecycle and configuration."""
    bot_config = BotConfig()
    setup_logging(
        log_level=bot_config.log_level,
        json_logs=bot_config.json_logs,
    )

    token = bot_config.token.get_secret_value()
    if not token:
        logger.critical(
            "missing_token",
            message="TOKEN environment variable is not set in .env",
        )
        sys.exit(1)

    sentry_active = init_sentry(
        bot_config.sentry_dsn,
        release=VERSION,
        environment=bot_config.environment,
        secrets=(token,),
    )
    logger.info("error_tracking", sentry_enabled=sentry_active)

    async with Tg9Bot(bot_config=bot_config) as bot:
        await bot.start(token)


if __name__ == "__main__":
    if sys.platform != "win32":
        with contextlib.suppress(ImportError):
            import uvloop

            uvloop.install()
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(main())
