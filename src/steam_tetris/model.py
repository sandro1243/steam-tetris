"""Plain data objects shared by all modules."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


class Reason(Enum):
    """Why a game cannot be moved (to a certain library)."""

    TOOL = "tool"
    EXCLUDED = "excluded"
    STATE = "state"
    BAD_INSTALLDIR = "bad_installdir"
    MISSING_FILES = "missing_files"
    SHARED_INSTALLDIR = "shared_installdir"
    DUPLICATE = "duplicate"
    LINKED = "linked"
    UNREADABLE = "unreadable"
    LIBRARY = "library"
    TARGET_NO_SYMLINKS = "target_no_symlinks"
    TARGET_COMPATDATA = "target_compatdata"
    TARGET_EXISTS = "target_exists"


@dataclass(frozen=True)
class DiskInfo:
    """What the platform knows about the file system below a path."""

    key: str
    label: str
    fstype: str
    total: int
    free: int
    system: bool = False
    symlinks: bool = True
    usable_target: bool = True


@dataclass(eq=False)
class Disk:
    number: int
    info: DiskInfo
    buffer: int
    libraries: list[Library] = field(default_factory=list)

    @property
    def label(self) -> str:
        return self.info.label

    @property
    def free(self) -> int:
        return self.info.free

    @property
    def total(self) -> int:
        return self.info.total

    @property
    def room(self) -> int:
        """Free space beyond the buffer; negative when below it."""
        return self.free - self.buffer


@dataclass(eq=False)
class Library:
    path: Path
    steamapps: Path
    disk: Disk
    games: list[Game] = field(default_factory=list)
    problem: str | None = None


@dataclass(eq=False)
class Game:
    appid: int
    name: str
    installdir: str
    size_on_disk: int
    last_played: int | None
    state_flags: int
    manifest: Path
    library: Library
    blocked: Reason | None = None
    is_tool: bool = False
    # Filled by scan.measure(): everything that travels with the game.
    move_bytes: int = 0
    has_symlinks: bool = False


@dataclass(eq=False)
class Inventory:
    steam_root: Path
    libraries: list[Library]
    disks: list[Disk]
    missing_libraries: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def games(self) -> list[Game]:
        return [game for library in self.libraries for game in library.games]


@dataclass(frozen=True, eq=False)
class Move:
    game: Game
    target: Library

    @property
    def source(self) -> Library:
        return self.game.library


@dataclass(eq=False)
class Plan:
    moves: list[Move]
    disk: Disk | None  # where the space becomes available
    free_after: dict[int, int]  # disk number -> bytes
    proven: bool = True  # the search was exhaustive
    missing: int = 0  # bytes that cannot be freed; > 0 means: no plan
    possible: int = 0  # usable bytes that could be reached at most
    skipped: list[tuple[Game, Library | None, Reason]] = field(default_factory=list)

    @property
    def copy_bytes(self) -> int:
        return sum(move.game.move_bytes for move in self.moves)
