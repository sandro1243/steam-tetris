"""Finding games nobody plays and folders that uninstalling leaves behind."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from .errors import MoveError
from .model import Game, Inventory, Library
from .tree import snapshot

DAY = 86400
FIRST_SHORTCUT_ID = 0x80000000  # non-Steam games added by the user


@dataclass(frozen=True)
class Leftover:
    kind: str  # compatdata or shadercache
    appid: int
    path: Path
    size: int


def stale_games(inventory: Inventory, days: int, now: float) -> tuple[list[Game], list[Game]]:
    """(not played for more than `days`, never or unknown), largest first."""
    games = sorted((game for game in inventory.games if not game.is_tool),
                   key=lambda game: (-game.size_on_disk, game.appid))
    old = [g for g in games if g.last_played and now - g.last_played > days * DAY]
    return old, [g for g in games if not g.last_played]


def leftovers_of(library: Library, appid: int) -> list[Leftover]:
    found = []
    for kind in ("compatdata", "shadercache"):
        path = library.steamapps / kind / str(appid)
        if path.is_dir() and not path.is_symlink():
            try:
                size = snapshot(path).size
            except (OSError, MoveError):
                size = 0
            found.append(Leftover(kind, appid, path, size))
    return found


def orphans(inventory: Inventory) -> list[Leftover]:
    """Leftovers of games that are not installed in any library."""
    if inventory.missing_libraries:
        return []  # the games may simply be on the missing disk
    installed = set()
    for library in inventory.libraries:
        for file in library.steamapps.glob("appmanifest_*.acf"):
            installed.add(file.stem.partition("_")[2])
    found = []
    for library in inventory.libraries:
        names: set[str] = set()
        for kind in ("compatdata", "shadercache"):
            try:
                names.update(os.listdir(library.steamapps / kind))
            except OSError:
                pass
        for name in sorted(names):
            if name.isdigit() and 0 < int(name) < FIRST_SHORTCUT_ID and name not in installed:
                found += leftovers_of(library, int(name))
    return sorted(found, key=lambda item: (-item.size, item.appid, item.kind))
