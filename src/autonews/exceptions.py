"""Project-specific exceptions."""


class AutoNewsError(RuntimeError):
    """Base exception for user-facing workflow errors."""


class MissingOpenAIConfig(AutoNewsError):
    """Raised when an OpenAI operation lacks project-local credentials."""


class ConfigError(AutoNewsError):
    """Raised when project configuration is invalid."""


class SupabaseError(AutoNewsError):
    """Raised when mirroring a run into Supabase fails."""


class LarkBaseError(AutoNewsError):
    """Raised when mirroring a run into a Lark Base table fails."""


class LarkWikiError(AutoNewsError):
    """Raised when publishing a run into a Lark Wiki document fails."""


class PublicationGateError(AutoNewsError):
    """Raised when a run is too incomplete or unhealthy to publish."""
