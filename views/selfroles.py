"""Interactive self-assignable roles view and persistent menu button."""

from __future__ import annotations

import discord

from core.context import bot_from
from core.embeds import error_embed, info_embed, make_embed, success_embed
from core.logger import get_logger
from services.selfroles import assignable_selfroles
from views.base import BaseView

logger = get_logger()

PICKER_EMBED_DESCRIPTION = (
    "Use the menu below to assign or remove roles:\n"
    "• Roles with checkmarks are currently assigned to you.\n"
    "• Check or uncheck roles and submit to update."
)


class SelfRoleSelect(discord.ui.Select):
    """Dropdown menu populated with self-assignable roles."""

    def __init__(
        self,
        roles: list[discord.Role],
        member: discord.Member,
        row: int = 0,
        placeholder: str = "Select roles to assign or remove...",
    ) -> None:
        self.roles_map = {r.id: r for r in roles}
        options = []

        for role in roles[:25]:
            has_role = role in member.roles
            options.append(
                discord.SelectOption(
                    label=role.name[:100],
                    value=str(role.id),
                    description="Assigned (uncheck to remove)" if has_role else "Click to assign",
                    default=has_role,
                )
            )

        super().__init__(
            placeholder=placeholder,
            min_values=0,
            max_values=min(len(options), 25),
            options=options,
            row=row,
        )

    async def callback(self, interaction: discord.Interaction) -> None:
        """Apply the member's selection, re-checking that every added role is still safe."""
        if not interaction.guild or not isinstance(interaction.user, discord.Member):
            await interaction.response.send_message(
                "This can only be used in a server.", ephemeral=True
            )
            return

        member = interaction.user
        selected_ids = {int(v) for v in self.values}

        # The menu may be minutes old: an admin could since have un-configured a role or given
        # it dangerous permissions. Only roles that are safe *right now* may be added.
        safe_ids = {
            r.id for r in await assignable_selfroles(bot_from(interaction), interaction.guild)
        }

        to_add: list[discord.Role] = []
        to_remove: list[discord.Role] = []
        refused: list[discord.Role] = []

        for role_id, role in self.roles_map.items():
            if role_id in selected_ids and role not in member.roles:
                (to_add if role_id in safe_ids else refused).append(role)
            elif role_id not in selected_ids and role in member.roles:
                to_remove.append(role)

        if not to_add and not to_remove and not refused:
            embed = info_embed(
                title="No Changes",
                description="Your role selections are identical to your current roles.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        try:
            if to_add:
                await member.add_roles(*to_add, reason="Self-assigned roles via TG9")
            if to_remove:
                await member.remove_roles(*to_remove, reason="Self-removed roles via TG9")
        except discord.Forbidden:
            embed = error_embed(
                title="Permission Error",
                description="I cannot update some of these roles. Ensure my role is placed higher than them.",
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return

        fields = []
        if to_add:
            fields.append(("Added Roles", ", ".join(r.mention for r in to_add), False))
        if to_remove:
            fields.append(("Removed Roles", ", ".join(r.mention for r in to_remove), False))
        if refused:
            fields.append(
                (
                    "No Longer Available",
                    ", ".join(r.mention for r in refused)
                    + "\nThese roles can no longer be self-assigned.",
                    False,
                )
            )

        embed = success_embed(
            title="Roles Updated" if (to_add or to_remove) else "Roles Unavailable",
            description="Your self-assigned roles have been updated.",
            fields=fields,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)


class SelfRoleSelectView(BaseView):
    """Ephemeral view displaying the dropdown role picker."""

    denied_message = "You cannot use another member's role menu."

    def __init__(
        self, roles: list[discord.Role], member: discord.Member, timeout: float = 180.0
    ) -> None:
        super().__init__(invoker_id=member.id, timeout=timeout)
        for index, chunk_start in enumerate(range(0, min(len(roles), 125), 25)):
            chunk = roles[chunk_start : chunk_start + 25]
            placeholder = (
                "Select roles to assign or remove..."
                if len(roles) <= 25
                else f"Select roles ({chunk_start + 1}-{chunk_start + len(chunk)})..."
            )
            self.add_item(SelfRoleSelect(chunk, member, row=index, placeholder=placeholder))


async def open_role_picker(interaction: discord.Interaction) -> None:
    """Respond to ``interaction`` with an ephemeral picker of the roles assignable right now."""
    guild = interaction.guild
    if not guild or not isinstance(interaction.user, discord.Member):
        await interaction.response.send_message(
            "This can only be used in a server.", ephemeral=True
        )
        return

    roles = await assignable_selfroles(bot_from(interaction), guild)
    if not roles:
        embed = error_embed(
            title="No Self-Roles Available",
            description=(
                "This server has no self-assignable roles right now. Roles that were deleted, "
                "placed above my highest role or given moderation permissions are not offered."
            ),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)
        return

    embed = make_embed(title="🎭 Self-Assignable Roles", description=PICKER_EMBED_DESCRIPTION)
    view = SelfRoleSelectView(roles=roles, member=interaction.user)
    await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


class PersistentSelfRoleView(BaseView):
    """Persistent button view stationed in channels to launch ephemeral role pickers."""

    def __init__(self) -> None:
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Pick Roles",
        style=discord.ButtonStyle.primary,
        emoji="🎭",
        custom_id="tg9:selfroles:open_picker",
    )
    async def open_picker_button(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        """Dynamically fetch self-roles for this guild and open an ephemeral picker."""
        await open_role_picker(interaction)
