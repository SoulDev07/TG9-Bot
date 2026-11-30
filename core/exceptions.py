"""Custom exceptions for bot commands and checks."""

from discord.ext import commands


class UserFacingError(commands.CommandError):
    """An anticipated failure whose message is shown to the user as an error embed.

    Raise this from commands, services and views instead of building an error embed, sending it
    and returning; the central error handlers render it (ephemerally) for every command path.
    """

    def __init__(self, message: str, *, title: str = "Error!") -> None:
        self.title = title
        self.user_message = message
        super().__init__(message)


class UserNotOwner(commands.CommandError):
    """Exception raised when a user is not the owner of the bot."""

    def __init__(self, custom_message: str = "You cannot run this Command!") -> None:
        self.message = custom_message
        super().__init__(self.message)


class UserNotGuildOwner(commands.CheckFailure):
    """Exception raised when a command requires guild ownership."""

    def __init__(
        self, message: str = "You must be the server owner to execute this command!"
    ) -> None:
        super().__init__(message)


class MissingRoleOrPermission(commands.CheckFailure):
    """Exception raised when a user lacks required guild roles and permissions."""

    def __init__(self, role_type: str, missing_permissions: list[str]) -> None:
        self.role_type = role_type
        self.missing_permissions = missing_permissions
        perms_str = ", ".join(f"`{p}`" for p in missing_permissions) if missing_permissions else ""
        super().__init__(
            f"You require a designated **{role_type.capitalize()}** role"
            + (f" or permission: {perms_str}" if perms_str else "")
            + " to run this command."
        )


class HierarchyError(commands.CheckFailure):
    """Exception raised when a role hierarchy conflict prevents moderation."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


class ModuleDisabled(commands.CheckFailure):
    """Exception raised when a command is executed in a disabled guild module."""

    def __init__(self, module_name: str) -> None:
        self.module_name = module_name
        super().__init__(f"The `{module_name}` module is disabled on this server.")
