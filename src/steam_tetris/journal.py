"""On-disk record of the move in progress, and a lock against second instances."""

from __future__ import annotations

import json
import os
import sys
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from pathlib import Path

from .config import state_dir
from .errors import RecoveryConflict, SteamTetrisError
from .tree import sync_dir

COPY = "copy"  # only the staging folder was touched
PUBLISH = "publish"  # the staged copy is complete and verified
CLEAN = "clean"  # the game is at its target, only rubbish is left


@dataclass
class Part:
    kind: str
    path: list[str]  # below steamapps
    source_digest: str = ""
    target_digest: str = ""


@dataclass
class Entry:
    phase: str
    appid: int
    name: str
    source: str  # steamapps folders
    target: str
    manifest_digest: str
    parts: list[Part]


class Journal:
    def __init__(self, folder: Path | None = None):
        self.folder = folder or state_dir()
        self.path = self.folder / "journal.json"

    def exists(self) -> bool:
        return os.path.lexists(self.path)

    def write(self, entry: Entry) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(asdict(entry), handle, indent=1)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, self.path)
        sync_dir(self.folder)

    def read(self) -> Entry:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            data["parts"] = [Part(**part) for part in data["parts"]]
            entry = Entry(**data)
            if entry.phase not in (COPY, PUBLISH, CLEAN):
                raise ValueError(entry.phase)
            entry.appid = int(entry.appid)
            return entry
        except (OSError, ValueError, TypeError, KeyError) as error:
            raise RecoveryConflict(f"Das Protokoll {self.path} ist nicht lesbar: {error}") from error

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)
        sync_dir(self.folder)

    @contextmanager
    def lock(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        with open(self.folder / "lock", "a+b") as handle:
            try:
                if sys.platform == "win32":
                    import msvcrt

                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise SteamTetrisError("Steam Tetris läuft bereits in einem anderen Fenster.") from None
            yield
