# Tg9 Discord Bot

<div align="center">
  <img src="./assets/bot_icon.png" alt="Tg9 Discord Bot" width="200">
</div>

<p align="center">
  <a href="https://www.python.org/">
    <img src="https://img.shields.io/badge/python-3.12%2B-3670A0?logo=python&logoColor=ffdd54" alt="Python 3.12+">
  </a>
  <a href="https://github.com/Rapptz/discord.py/">
     <img src="https://img.shields.io/badge/discord.py-2.x-blue.svg" alt="discord.py 2.x">
  </a>
  <a href="https://github.com/SoulDev07/TG9-Bot/pulls">
    <img src="https://img.shields.io/badge/PRs-welcome-brightgreen.svg" alt="Pull requests welcome">
  </a>
  <a href="LICENSE">
    <img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="MIT License">
  </a>
</p>

Tg9 is a modern, general-purpose, plug-and-play Discord bot built with Python 3.12+ and [discord.py 2.x](https://github.com/Rapptz/discord.py). It brings a variety of features to enhance the server experience.

---

## Table of Contents

- [Features](#features)
- [Requirements](#requirements)
- [Quick Start](#quick-start)
- [Configuration](#configuration)
- [Command Summary](#command-summary)
- [Support](#support)
- [License](#license)

---

## Features

- **Zero-Config Onboarding**: Safe defaults are automatically provisioned upon joining any server (`on_guild_join`). No required manual database pre-configuration.
- **In-Discord Interactive Setup**: Configure the bot via `/setup` wizard or `/settings` dashboard using native `discord.ui.View` dropdowns and toggles.
- **Settings Backup & Clone**: Export server configurations as validated JSON with `/settings export` and import/clone with preview verification using `/settings import`.
- **Comprehensive Moderation Suite**: Full enforcement toolkit with Discord role hierarchy safety:
  - Timeouts (`/timeout`, `/untimeout`), kicks (`/kick`), bans (`/ban`), temporary bans with auto-unban (`/tempban`), softbans (`/softban`), unbans with optional single-use invite (`/unban`), pre-emptive hackbans (`/hackban`), and bulk massbans (`/massban`).
  - Announcements (`/announce`) and channel slowmode controls (`/slowmode`).
- **Tiered Warnings & Auto-Escalation**: Configurable warning points, automatic decay windows, custom reason presets, and threshold-based auto-escalations (timeout, kick, ban, softban) via `/warn` and `/warnset`.
- **Granular Message Cleanup**: Bulk purge messages with filters: by user, bot commands/responses, embeds, attachments, containing keywords, or after a specific message ID (`/purge`).
- **Self-Assignable Roles**: Safe role menus with `/selfroles` and `/selfrole`, preventing privilege escalation by re-checking hierarchy and permissions on every offer and assignment.
- **Staff Role Tiers**: Configure server-specific Administrator and Moderator roles (`/roles`) mapped into permission checks.
- **Welcome System**: Configurable welcome channel, custom message templates with variables, member ping isolation, and preview testing (`/welcome`).
- **Reminders**: One-off personal reminders (`/remindme`) and recurring channel-bound announcements (`/remindrepeat`).
- **Interactive Embed Builder**: Visual embed creator and live message editor (`/builder`, `/edit message`, `/edit embed`).
- **General Utilities**: Bot uptime and stats (`/info`), gateway latency (`/ping`), server lookup (`/server`), user/server info lookups (`/userinfo`, `/serverinfo`), and avatars (`/avatar`).
- **Entertainment Mini-Games**: Button-driven Rock, Paper, Scissors (`/rps`), coin flip (`/coinflip`), dice rolls (`/roll`), and magic 8-ball (`/8ball`).
- **Bot Owner Operations**: Application command tree synchronization (`!sync`), runtime extension reloading (`!load`, `!unload`, `!reload`, `!cogs`), persistent presence rotation (`!status`), global user blacklists (`!blacklist`), and safe shutdown (`!shutdown`).
- **Data & Privacy Lifecycle**: Self-service server erasure (`/data delete`) and automatic post-departure data retention cleanup.

---

## Requirements

- **Python 3.12+**
- **[uv](https://astral.sh/uv/)** (recommended fast package and project manager)
- A Discord Application and Bot Token from the [Discord Developer Portal](https://discord.com/developers/applications)
- **Privileged Gateway Intents** (enabled in Developer Portal and bot code):
  - **Message Content Intent** (required for prefix commands)
  - **Server Members Intent** (required for welcome messages and accurate member lookups)
- **OAuth2 Scopes** when inviting the bot:
  - `bot`
  - `applications.commands` (required for slash commands to register)

---

## Quick Start

### 1. Clone the repository

```bash
git clone https://github.com/SoulDev07/TG9-Bot.git
cd TG9-Bot
```

### 2. Install dependencies

Using `uv`:

```bash
uv sync
```

### 3. Configure environment variables

Copy the example environment file:

```bash
cp .env.example .env
```

Edit `.env` and fill in your bot token:

```env
TOKEN=your_discord_bot_token_here
```

*(Optional)* You can also configure `OWNERS` (comma-separated user IDs), `LOG_LEVEL`, `SENTRY_DSN`, or `DATABASE_PATH` in `.env`.

### 4. Run the bot

```bash
uv run python bot.py
```

### 5. Synchronize slash commands

To prevent hitting Discord rate limits on startup, Tg9 uses explicit owner-gated command tree synchronization:

- For testing in a specific guild (instant):
  ```text
  !sync <guild_id>
  ```
- For global synchronization across all guilds:
  ```text
  !sync global
  ```

---

## Configuration

Tg9 cleanly separates static boot settings from dynamic per-guild settings:

### Static Boot Configuration (`.env` & `config.json`)

| Variable / Key | Default | Description |
| --- | --- | --- |
| `TOKEN` | *(Required)* | Discord bot application token |
| `OWNERS` | `[]` | Discord user IDs with bot-owner access |
| `LOG_LEVEL` | `INFO` | Logging verbosity (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |
| `JSON_LOGS` | `false` | Machine-readable JSON logs for production |
| `DATABASE_PATH` | `data/tg9.db` | Path to the SQLite database file |
| `SENTRY_DSN` | `null` | Optional Sentry DSN for crash reporting |
| `ENVIRONMENT` | `production` | Environment label attached to Sentry events |
| `DATA_RETENTION_DAYS` | `30` | Days to retain server data after the bot leaves |

### Dynamic Server Settings (In-Discord)

Every server manages its own settings independently using `/setup` or `/settings`:

- **Prefix**: Per-server text prefix for hybrid commands.
- **ModLog Channel**: Destination channel for case audit cards.
- **Welcome Channel & Template**: Automated welcome greetings for new members.
- **Staff Roles**: Configured Administrator and Moderator role tiers (`/roles`).
- **Module Toggles**: Enable or disable any feature module (`moderation`, `selfroles`, `warnings`, `cases`, `cleanup`, `reminders`, `welcome`, `fun`, `general`).

---

## Command Summary

| Category | Primary Commands | Description |
| --- | --- | --- |
| **Setup & Settings** | `/setup`, `/settings`, `/settings export`, `/settings import`, `/roles` | Onboarding wizard, toggle dashboard, configuration backup, staff roles |
| **Moderation** | `/kick`, `/ban`, `/softban`, `/tempban`, `/unban`, `/hackban`, `/massban`, `/timeout`, `/untimeout` | Enforcement actions with role hierarchy checks |
| **Utility** | `/say`, `/embed`, `/slowmode`, `/announce` | Channel announcements, slowmode control, and messaging |
| **Warnings** | `/warn`, `/warnings user`, `/warnings pardon`, `/warnset` | Point-based warnings, decay windows, and auto-escalation thresholds |
| **Cases** | `/case view`, `/case edit`, `/cases user` | Numbered audit cases with in-place card editing |
| **Cleanup** | `/purge [messages/user/bot/contains/embeds/files/after]` | Granular message deletion suite |
| **Self Roles** | `/selfroles`, `/selfrole [add/remove/list/post]` | User-assignable role picker and administrative configuration |
| **Reminders** | `/remindme`, `/remindrepeat`, `/reminders [list/delete]` | Personal reminders and scheduled recurring channel messages |
| **Welcome** | `/welcome`, `/welcome channel`, `/welcome message`, `/welcome test` | Custom member join messages and templates |
| **Builder** | `/builder`, `/edit message`, `/edit embed` | Interactive embed designer and message editor |
| **General** | `/info`, `/ping`, `/prefix`, `/server`, `/poll`, `/userinfo`, `/serverinfo`, `/avatar`, `/help` | Bot metrics, server links, native polls, user and guild lookups |
| **Fun** | `/coinflip`, `/rps`, `/roll`, `/8ball` | Entertaining mini-games and interactive button games |
| **Data** | `/data`, `/data delete` | Data retention policy info and self-service server data deletion |
| **Owner** | `!sync`, `!load`, `!unload`, `!reload`, `!cogs`, `!blacklist`, `!status`, `!shutdown` | Bot owner operations, extension control, blacklist, and presence rotation |

---

## Support

Need help or want to test the bot?
- Join the support server: [TG9 CITY](https://discord.gg/dq6mrR433w)
- Open an issue or discussion on [GitHub](https://github.com/SoulDev07/TG9-Bot/issues)

---

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.
