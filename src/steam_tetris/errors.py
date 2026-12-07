"""Exceptions with user-facing (German) messages."""


class SteamTetrisError(Exception):
    """Base class; the message is shown to the user as is."""


class ConfigError(SteamTetrisError):
    pass


class SteamNotFound(SteamTetrisError):
    pass


class SteamControlError(SteamTetrisError):
    pass


class MoveError(SteamTetrisError):
    """A game was not moved; everything is as it was before."""


class PendingJournal(SteamTetrisError):
    """An interrupted move has to be resolved first."""


class RecoveryConflict(SteamTetrisError):
    """Files changed behind our back; nothing is deleted automatically."""
