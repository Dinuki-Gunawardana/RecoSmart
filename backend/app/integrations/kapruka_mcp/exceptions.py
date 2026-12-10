"""Exceptions for the read-only Kapruka MCP integration."""


class KaprukaMCPError(Exception):
    """Base exception for Kapruka MCP integration failures."""


class KaprukaToolNotAllowedError(KaprukaMCPError):
    """Raised when a prohibited or non-allowlisted MCP tool is requested."""


class KaprukaToolUnavailableError(KaprukaMCPError):
    """Raised when an allowlisted tool is not advertised by the live MCP server."""


class KaprukaConnectionError(KaprukaMCPError):
    """Raised when connecting to or communicating with the MCP endpoint fails."""


class KaprukaTimeoutError(KaprukaMCPError):
    """Raised when an MCP connection or tool invocation exceeds its timeout."""


class KaprukaRateLimitError(KaprukaMCPError):
    """Raised when the Kapruka MCP server reports a rate-limit condition."""


class KaprukaResponseError(KaprukaMCPError):
    """Raised when an MCP tool returns an error or malformed payload."""
