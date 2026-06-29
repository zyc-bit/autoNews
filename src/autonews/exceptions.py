"""Project-specific exceptions."""


class AutoNewsError(RuntimeError):
    """Base exception for user-facing workflow errors."""


class MissingAnthropicConfig(AutoNewsError):
    """Raised when a Claude operation lacks project-local credentials."""


class ConfigError(AutoNewsError):
    """Raised when project configuration is invalid."""


class SupabaseError(AutoNewsError):
    """Raised when mirroring a run into Supabase fails."""
