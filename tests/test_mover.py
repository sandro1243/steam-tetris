import errno
import os
import shutil
import sys

import pytest
from conftest import tree

from steam_tetris.config import GB
from steam_tetris.errors import MoveError, PendingJournal, RecoveryConflict, SteamControlError
from steam_tetris.journal import Journal
from steam_tetris.model import Move, Reason
from steam_tetris.mover import Mover
from steam_tetris.planner import Planner
from steam_tetris.scan import measure, target_reason

posix = pytest.mark.skipif(sys.platform == "win32", reason="POSIX")
WINDOWS = sys.platform == "win32"


class Crash(BaseException):
    """Like a power failure: nothing gets to clean up."""


class Setup:
    def __init__(self, world, tmp_path):
        self.world = world
        self.a = world.libraries[0]
        self.b = world.add_library("B")
        world.add_game(self.a, 10, name="Spiel", compat=True)
        world.add_workshop(self.a, 10)
        world.add_game(self.a, 20)
        self.journal = Journal(tmp_path / "state")
        self.before = tree(self.a / "steamapps"), tree(self.b / "steamapps")

    def move(self):
        inv = self.world.scan()
        game = next(g for g in inv.games if g.appid == 10)
        measure(game)
        target = next(x for x in inv.libraries if x is not game.library)
        return Move(game, target)

    def mover(self, checkpoint=lambda s: None, running=lambda: False):
        return Mover(self.world.config, self.journal, running, checkpoint=checkpoint)

    def where(self):
        """'a' or 'b'; fails unless the game is complete there and gone elsewhere."""
        now = tree(self.a / "steamapps"), tree(self.b / "steamapps")
        mine = {k: v for k, v in self.before[0].items()
                if k == "appmanifest_10.acf" or "/" in k and "20" not in k.split("/")[1]}
        mine = {k: v for k, v in mine.items() if k != "workshop/content"}
        parents = {"common", "compatdata", "workshop", "workshop/content", "libraryfolders.vdf"}
        strip = lambda t: {k: v for k, v in t.items() if k not in parents and "game20" not in k
                           and k != "appmanifest_20.acf"}
        assert "appmanifest_20.acf" in now[0] and "common/game20/data/big.bin" in now[0]
        assert not self.journal.exists()
        if strip(now[0]) == mine and not strip(now[1]):
            return "a"
        assert strip(now[1]) == mine and not strip(now[0])
        return "b"


@pytest.fixture
def s(world, tmp_path):
    setup = Setup(world, tmp_path)
    if WINDOWS:
        world.disks.set(setup.b)
    return setup


def test_move_takes_everything_along(s):
    s.mover().move(s.move())
    assert s.where() == "b"
    assert (s.b / "steamapps/compatdata/10/pfx/drive_c/save.dat").read_bytes() == b"precious"


@posix
def test_symlinks_are_kept_and_not_followed(s):
    s.mover().move(s.move())
    dos = s.b / "steamapps/compatdata/10/pfx/dosdevices"
    assert os.readlink(dos / "z:") == "/" and os.readlink(dos / "c:") == "../drive_c"
    assert os.path.exists("/etc")


def steps_of(s):
    names = []
    s.mover(names.append).move(s.move())
    return names


def nth(n, error):
    count = 0

    def checkpoint(step):
        nonlocal count
        count += 1
        if count == n:
            raise error
    return checkpoint


def fresh(world_base, tmp_path, label):
    from conftest import World
    return Setup(World(world_base / label), tmp_path / label)


def test_crash_at_every_step_then_recover(s, tmp_path):
    total = len(steps_of(s))
    assert total > 12
    outcomes = set()
    for n in range(1, total + 1):
        t = fresh(tmp_path / "w", tmp_path, str(n))
        with pytest.raises(Crash):
            t.mover(nth(n, Crash())).move(t.move())
        if t.journal.exists():
            with pytest.raises(PendingJournal):
                t.mover().move(t.move())
            t.mover().recover()
        outcomes.add(t.where())
    assert outcomes == {"a", "b"}


def test_crash_during_recovery(s, tmp_path):
    total = len(steps_of(s))
    for n in range(1, total + 1):
        for k in range(1, total):
            t = fresh(tmp_path / "w", tmp_path, f"{n}-{k}")
            with pytest.raises(Crash):
                t.mover(nth(n, Crash())).move(t.move())
            if not t.journal.exists():
                break
            try:
                t.mover(nth(k, Crash())).recover()
                done = True
            except Crash:
                done = False
                if t.journal.exists():
                    t.mover().recover()
            t.where()
            if done:
                break


@pytest.mark.parametrize("error", [OSError(errno.ENOSPC, "voll"), KeyboardInterrupt()])
def test_errors_leave_the_game_in_one_place(s, tmp_path, error):
    total = len(steps_of(s))
    for n in range(1, total + 1):
        t = fresh(tmp_path / "w", tmp_path, str(n))
        try:
            t.mover(nth(n, error)).move(t.move())
            expected = "b"
        except MoveError:
            expected = "a"
        except KeyboardInterrupt:
            expected = None
        where = t.where()
        assert expected in (None, where) or n == total


def test_roll_back_at_every_publish_step(s, tmp_path):
    """Changed source after a crash: the copy must go, the source stays."""
    names = steps_of(s)
    first = names.index("rename common") + 1
    last = names.index("rename appmanifest_10.acf") + 1
    for n in range(first, last + 1):
        t = fresh(tmp_path / "w", tmp_path, str(n))
        with pytest.raises(Crash):
            t.mover(nth(n, Crash())).move(t.move())
        save = t.a / "steamapps/compatdata/10/pfx/drive_c/save.dat"
        save.write_bytes(b"new save game")
        t.mover().recover()
        assert save.read_bytes() == b"new save game"
        t.before = tree(t.a / "steamapps"), None
        assert t.where() == "a"


def test_conflict_deletes_nothing(s):
    def checkpoint(step):
        if step == "rename appmanifest_10.acf":  # now the manifest is in both places
            raise Crash
    with pytest.raises(Crash):
        s.mover(checkpoint).move(s.move())
    for lib in (s.a, s.b):
        (lib / "steamapps/compatdata/10/pfx/drive_c/save.dat").write_bytes(lib.name.encode())
    before = tree(s.a), tree(s.b)
    with pytest.raises(RecoveryConflict):
        s.mover().recover()
    assert (tree(s.a), tree(s.b)) == before and s.journal.exists()


def test_unmounted_disk_is_not_mistaken(s):
    with pytest.raises(Crash):
        s.mover(nth(8, Crash())).move(s.move())
    s.b.rename(s.b.with_name("weg"))
    before = tree(s.a)
    with pytest.raises(RecoveryConflict):
        s.mover().recover()
    assert tree(s.a) == before
    s.b.with_name("weg").rename(s.b)
    s.mover().recover()
    s.where()


def test_full_target(s, monkeypatch):
    usage = shutil.disk_usage(s.b)
    monkeypatch.setattr(shutil, "disk_usage", lambda p: usage._replace(free=1000))
    with pytest.raises(MoveError, match="Platz"):
        s.mover().move(s.move())
    assert s.where() == "a"


def test_source_changes_while_copying(s):
    def checkpoint(step):
        if step == "flush":
            (s.a / "steamapps/common/game10/data/new").write_text("x")
    with pytest.raises(MoveError):
        s.mover(checkpoint).move(s.move())
    assert (s.a / "steamapps/common/game10/data/new").exists()
    assert not (s.b / "steamapps/common/game10").exists() and not s.journal.exists()


def test_damaged_copy_is_noticed(s):
    def checkpoint(step):
        if step == "flush":
            (s.b / "steamapps/.steam-tetris/10/common/data/big.bin").write_bytes(b"short")
    with pytest.raises(MoveError):
        s.mover(checkpoint).move(s.move())
    assert s.where() == "a"


def test_refuses_while_steam_runs(s):
    with pytest.raises(SteamControlError):
        s.mover(running=lambda: True).move(s.move())
    assert s.where() == "a"


def test_steam_starting_in_between(s):
    answers = iter([False, True])
    with pytest.raises(MoveError):
        s.mover(running=lambda: next(answers)).move(s.move())
    assert s.where() == "a"


def test_old_compatdata_at_target_is_kept(s):
    old = s.b / "steamapps/compatdata/10"
    old.mkdir(parents=True)
    move = s.move()
    assert target_reason(move.game, move.target) is Reason.TARGET_COMPATDATA
    with pytest.raises(MoveError):
        s.mover().move(move)
    assert old.is_dir()
    s.world.disks.set(s.b, free=90 * GB)
    planner = Planner(s.world.scan(), s.world.config)
    assert any(r is Reason.TARGET_COMPATDATA for _, _, r in planner.skipped)


@posix
def test_no_compatdata_to_ntfs(s):
    s.world.disks.set(s.b, symlinks=False)
    move = s.move()
    assert target_reason(move.game, move.target) is Reason.TARGET_NO_SYMLINKS


@posix
@pytest.mark.skipif(not WINDOWS and os.geteuid() == 0, reason="root darf alles")
def test_read_only_folders_can_be_deleted(s):
    folder = s.a / "steamapps/common/game10/data"
    folder.chmod(0o500)
    s.mover().move(s.move())
    (s.b / "steamapps/common/game10/data").chmod(0o700)
    assert s.where() == "b"
