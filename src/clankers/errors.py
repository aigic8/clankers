class ClankersError(Exception):
    """Base error for the project."""


class ClickUpError(ClankersError):
    """ClickUp API or response error."""


class OpenTerminalError(ClankersError):
    """Open Terminal API or transport error."""


class AcpError(OpenTerminalError):
    """ACP protocol or configuration error."""


class TelegramError(ClankersError):
    """Telegram API error."""
