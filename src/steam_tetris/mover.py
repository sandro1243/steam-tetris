"""Moving one game, and finishing or undoing a move that was interrupted.

1. COPY     copy everything to <target>/.steam-tetris/<appid>, compare.
2. PUBLISH  rename the copies into place, add the app manifest at the target.
            Then rename the source manifest away: from here on Steam only
            knows the game at its target. Rename the source folders as well.
3. CLEAN    delete what was renamed away.

The phase is recorded before it begins. Until the source manifest is gone, the
source is complete; from then on, the target is. Files that changed in the
meantime are never deleted.
"""

from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path
from typing import Callable

from .config import Config
from .errors import MoveError, PendingJournal, RecoveryConflict, SteamControlError, SteamTetrisError
from .journal import CLEAN, COPY, PUBLISH, Entry, Journal, Part
from .model import Move
from .scan import block_reason, game_parts, read_game, target_reason
from .tree import copy_tree, remove_tree, snapshot, sync_dir, sync_filesystem

WORK = ".steam-tetris"
RESERVE = 512 * 1024**2
FORWARD, BACK = "forward", "back"


def file_digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Mover:
    def __init__(self, config: Config, journal: Journal, steam_running: Callable[[], bool],
                 progress: Callable[[int, int], None] = lambda done, total: None,
                 checkpoint: Callable[[str], None] = lambda step: None):
        self.config = config
        self.journal = journal
        self.steam_running = steam_running
        self.progress = progress
        self.checkpoint = checkpoint  # called before every step, for tests

    # --- moving -----------------------------------------------------------

    def move(self, move: Move) -> None:
        """Raises MoveError if the game stayed where it was."""
        if self.journal.exists():
            raise PendingJournal("Ein früheres Verschieben wurde unterbrochen. "
                                 "Bitte zuerst „steam-tetris recover“ ausführen.")
        self._require_stopped()
        try:
            entry, entries, total = self._prepare(move)
        except (OSError, ValueError) as error:
            raise MoveError(f"{move.game.name}: {error}") from error
        try:
            self._copy(entry, entries, total)
            self._finish(entry)
        except (Exception, KeyboardInterrupt) as error:
            if not self.journal.exists():
                if isinstance(error, KeyboardInterrupt):
                    raise
                raise MoveError(f"{entry.name}: {error}") from error
            outcome = self.recover()
            if isinstance(error, KeyboardInterrupt):
                raise
            if outcome == BACK:
                raise MoveError(f"{entry.name} bleibt, wo es war: {error}") from error

    def _require_stopped(self) -> None:
        if self.steam_running():
            raise SteamControlError("Steam läuft (wieder). Zum Verschieben muss es beendet sein.")

    def _prepare(self, move: Move):
        """Check everything again: files may have changed since the plan."""
        source, target = move.source, move.target
        game = read_game(move.game.manifest, source, {})
        if game.installdir != move.game.installdir or block_reason(game, self.config):
            raise MoveError(f"{game.name}: hat sich seit der Planung geändert")
        game.has_symlinks = move.game.has_symlinks
        if target_reason(game, target):
            raise MoveError(f"{game.name}: am Ziel liegt schon etwas oder es ist nicht nutzbar")
        work = target.steamapps / WORK
        for folder in (work, source.steamapps / WORK):
            if os.path.lexists(folder / str(game.appid)):
                raise MoveError(f"{game.name}: unerwarteter Ordner {folder / str(game.appid)}")
            if os.path.islink(folder):
                raise MoveError(f"{folder} ist ein Link")
        parts, entries, size, total = [], {}, 0, 0
        for kind, path in game_parts(game.appid, game.installdir):
            full = source.steamapps.joinpath(*path)
            if not os.path.lexists(full):
                continue
            shot = snapshot(full)
            if shot.symlinks and not target.disk.info.symlinks:
                raise MoveError(f"{game.name}: das Ziel kann keine Symlinks speichern")
            parts.append(Part(kind, list(path), shot.digest))
            entries[kind] = shot.entries
            size += shot.size
            total += sum(item[2] for item in shot.entries)
        usage = shutil.disk_usage(target.steamapps)
        if usage.free < size + min(RESERVE, usage.total // 100):
            raise MoveError(f"{game.name}: auf dem Ziel ist nicht genug Platz")
        return Entry(COPY, game.appid, game.name, str(source.steamapps), str(target.steamapps),
                     file_digest(game.manifest), parts), entries, total

    def _copy(self, entry: Entry, entries: dict, total: int) -> None:
        source, staging = Path(entry.source), self._staging(entry)
        self.checkpoint("journal")
        self.journal.write(entry)
        self.checkpoint("staging")
        staging.mkdir(parents=True)
        done = 0

        def progress(count: int) -> None:
            nonlocal done
            done += count
            self.checkpoint("chunk")
            self.progress(done, total)

        for part in entry.parts:
            self.checkpoint(f"copy {part.kind}")
            copy_tree(source.joinpath(*part.path), staging / part.kind, progress)
        copy_tree(self._source_manifest(entry), staging / "manifest")
        self.checkpoint("flush")
        sync_filesystem(staging)
        for part in entry.parts:
            shot = snapshot(staging / part.kind)
            if shot.entries != entries[part.kind]:
                raise MoveError("die Kopie stimmt nicht mit dem Original überein")
            part.target_digest = shot.digest
        if not self._source_unchanged(entry) or file_digest(
                staging / "manifest") != entry.manifest_digest:
            raise MoveError("das Original hat sich während des Kopierens geändert")
        self._require_stopped()
        entry.phase = PUBLISH
        self.checkpoint("journal publish")
        self.journal.write(entry)

    # --- shared by moving and recovering ------------------------------------

    @staticmethod
    def _staging(entry: Entry) -> Path:
        return Path(entry.target) / WORK / str(entry.appid)

    @staticmethod
    def _trash(entry: Entry) -> Path:
        return Path(entry.source) / WORK / str(entry.appid)

    @staticmethod
    def _source_manifest(entry: Entry) -> Path:
        return Path(entry.source) / f"appmanifest_{entry.appid}.acf"

    @staticmethod
    def _target_manifest(entry: Entry) -> Path:
        return Path(entry.target) / f"appmanifest_{entry.appid}.acf"

    def _pairs(self, entry: Entry):
        """(staged path, final path) of everything; the manifest comes last."""
        staging, target = self._staging(entry), Path(entry.target)
        for part in entry.parts:
            yield staging / part.kind, target.joinpath(*part.path)
        yield staging / "manifest", self._target_manifest(entry)

    def _rename(self, old: Path, new: Path) -> None:
        self.checkpoint(f"rename {old.name}")
        if os.path.lexists(new):
            raise RecoveryConflict(f"{new} existiert bereits")
        new.parent.mkdir(parents=True, exist_ok=True)
        os.rename(old, new)
        sync_dir(new.parent)
        sync_dir(old.parent)

    def _source_unchanged(self, entry: Entry) -> bool:
        try:
            return (file_digest(self._source_manifest(entry)) == entry.manifest_digest
                    and all(snapshot(Path(entry.source).joinpath(*part.path)).digest
                            == part.source_digest for part in entry.parts))
        except (OSError, MoveError):
            return False

    def _published_unchanged(self, entry: Entry) -> bool:
        """True if whatever is in place at the target is exactly our copy."""
        try:
            for part, (staged, final) in zip(entry.parts, self._pairs(entry)):
                if not os.path.lexists(staged) and (
                        snapshot(final).digest != part.target_digest):
                    return False
            if not os.path.lexists(self._staging(entry) / "manifest"):
                return file_digest(self._target_manifest(entry)) == entry.manifest_digest
            return True
        except (OSError, MoveError):
            return False

    def _finish(self, entry: Entry) -> None:
        """From PUBLISH to the end. May be repeated after an interruption."""
        for staged, final in self._pairs(entry):
            if os.path.lexists(staged):
                self._rename(staged, final)
            elif not os.path.lexists(final):
                raise RecoveryConflict(f"{final} fehlt")
        sync_filesystem(Path(entry.target))
        self._commit(entry)

    def _commit(self, entry: Entry) -> None:
        trash = self._trash(entry)
        trash.mkdir(parents=True, exist_ok=True)
        manifest = self._source_manifest(entry)
        if os.path.lexists(manifest):
            self._rename(manifest, trash / "manifest")
        for part in entry.parts:
            path = Path(entry.source).joinpath(*part.path)
            if os.path.lexists(path):
                if snapshot(path).digest != part.source_digest:
                    raise RecoveryConflict(f"{path} wurde inzwischen geändert")
                self._rename(path, trash / part.kind)
        entry.phase = CLEAN
        self.checkpoint("journal clean")
        self.journal.write(entry)
        self._clean(entry)

    def _clean(self, entry: Entry) -> None:
        for folder in (self._trash(entry), self._staging(entry)):
            self.checkpoint(f"delete {folder}")
            remove_tree(folder)
            try:
                folder.parent.rmdir()
            except OSError:
                pass  # missing or not empty
        self.checkpoint("journal clear")
        self.journal.clear()

    def _roll_back(self, entry: Entry) -> None:
        # The manifest first, so that Steam never sees a game without files.
        for staged, final in reversed(list(self._pairs(entry))):
            if not os.path.lexists(staged) and os.path.lexists(final):
                self._rename(final, staged)
        entry.phase = COPY
        self.checkpoint("journal back")
        self.journal.write(entry)
        self._clean(entry)

    # --- recovering ---------------------------------------------------------

    def recover(self) -> str:
        """Finish (FORWARD) or undo (BACK) the interrupted move."""
        entry = self.journal.read()
        if entry.phase == PUBLISH:  # the others only delete our own folders
            self._require_stopped()
        for path in (entry.source, entry.target):
            if not os.path.isdir(path):
                raise RecoveryConflict(f"{path} ist nicht erreichbar. Ist die Platte eingehängt?")
        try:
            return self._recover(entry)
        except OSError as error:
            raise SteamTetrisError(f"{entry.name}: Aufräumen fehlgeschlagen: {error}") from error

    def _recover(self, entry: Entry) -> str:
        if entry.phase == CLEAN:
            self._clean(entry)
            return FORWARD
        if entry.phase == COPY:
            self._clean(entry)
            return BACK
        in_source = os.path.lexists(self._source_manifest(entry))
        in_trash = os.path.lexists(self._trash(entry) / "manifest")
        if in_source and not in_trash:
            if self._source_unchanged(entry):
                try:
                    self._finish(entry)
                    return FORWARD
                except (OSError, RecoveryConflict):
                    if not os.path.lexists(self._source_manifest(entry)):
                        raise  # too late to go back
            if self._published_unchanged(entry):
                self._roll_back(entry)
                return BACK
        elif in_trash and not in_source and os.path.lexists(self._target_manifest(entry)):
            self._commit(entry)
            return FORWARD
        raise RecoveryConflict(
            f"{entry.name} wurde seit der Unterbrechung an beiden Orten verändert. "
            f"Es wird nichts automatisch gelöscht. Betroffen:\n"
            f"  {entry.source}\n  {entry.target}")
