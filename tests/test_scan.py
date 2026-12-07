import os
import sys

import pytest
import vdf

from steam_tetris.config import GB, Config, load_config
from steam_tetris.disks import LinuxDisks, find_mount, mount_key, parse_mountinfo
from steam_tetris.errors import ConfigError
from steam_tetris.model import Reason
from steam_tetris.scan import valid_installdir

posix = pytest.mark.skipif(sys.platform == "win32", reason="POSIX")


def test_reads_libraries_and_games(world):
    lib = world.add_library("Platte zwei")
    world.add_game(lib, 10, name="Spiel", size=5 * GB, played=1_700_000_000)
    world.add_library("weg").rename(world.base / "ausgehängt")
    inv = world.scan()
    assert [x.path.name for x in inv.libraries] == ["Steam", "Platte zwei"]
    assert len(inv.missing_libraries) == 1
    game, = inv.games
    assert (game.name, game.appid, game.installdir, game.size_on_disk, game.last_played, game.blocked) == (
        "Spiel", 10, "game10", 5 * GB, 1_700_000_000, None)


def test_last_played_from_localconfig(world):
    lib = world.libraries[0]
    world.add_game(lib, 10)
    world.add_game(lib, 11)
    conf = lib / "userdata" / "123" / "config"
    conf.mkdir(parents=True)
    (conf / "localconfig.vdf").write_text(
        vdf.dumps({"UserLocalConfigStore": {"Software": {"valve": {"Steam": {"apps": {
            "10": {"LastPlayed": "1600000000"}, "11": {"LastPlayed": "86400"}}}}}}}, pretty=True))
    assert [g.last_played for g in world.scan().games] == [1_600_000_000, None]


def test_blocked_games(world):
    lib = world.libraries[0]
    world.add_game(lib, 1, flags=1026)
    world.add_game(lib, 2, files=False)
    world.add_game(lib, 3, installdir="gleich")
    world.add_game(lib, 4, installdir="Gleich", files=False)
    world.add_game(lib, 5, name="Proton 9.0")
    world.add_game(lib, 228980)
    world.add_game(lib, 6, installdir="../../böse", files=False)
    world.add_game(lib, 7)
    world.config.exclude_appids = [7]
    got = {g.appid: g.blocked for g in world.scan().games}
    assert got[1] is Reason.STATE
    assert got[2] is Reason.MISSING_FILES
    assert got[3] is Reason.SHARED_INSTALLDIR and got[4]
    assert got[5] is got[228980] is Reason.TOOL
    assert got[6] is Reason.BAD_INSTALLDIR
    assert got[7] is Reason.EXCLUDED


def test_broken_manifest_is_a_warning(world):
    (world.libraries[0] / "steamapps" / "appmanifest_9.acf").write_text('"AppState" { kaputt')
    inv = world.scan()
    assert not inv.games and len(inv.warnings) == 1


@pytest.mark.parametrize("name", ["", ".", "..", "a/b", "a\\b", "../x", "a\0b"])
def test_invalid_installdir(name):
    assert not valid_installdir(name)


@posix
def test_symlinked_library_counts_once(world):
    lib = world.add_library("b")
    link = world.base / "link"
    link.symlink_to(lib)
    world.libraries.append(link)
    world.add_library("c")
    assert len(world.scan().libraries) == 3


MOUNTS = """\
22 1 0:30 /root / rw - overlay composefs ro
23 22 0:31 /var /var rw - btrfs /dev/nvme0n1p3 rw
24 23 0:32 /home /var/home rw - btrfs /dev/nvme0n1p3 rw
25 22 8:17 / /mnt/Spiele\\040neu rw - ext4 /dev/sdb1 rw
26 22 8:33 / /mnt/win rw - fuseblk /dev/sdc1 rw
"""


@posix
def test_same_library_under_two_paths_counts_once(world):
    # Behaves like a disk that is mounted twice: different paths, same folder.
    lib = world.add_library("lib2")
    world.add_game(lib, 10)
    twin = world.add_library("twin")
    (twin / "steamapps" / "common").rmdir()
    (twin / "steamapps").rmdir()
    (twin / "steamapps").symlink_to(lib / "steamapps")
    inventory = world.scan()
    assert len(inventory.libraries) == 2
    assert [(game.appid, game.blocked) for game in inventory.games] == [(10, None)]
    assert any("dieselbe Bibliothek" in text for text in inventory.warnings)


@posix
def test_mountinfo_groups_btrfs_subvolumes():
    mounts = parse_mountinfo(MOUNTS)
    var, home = find_mount(mounts, "/var/lib"), find_mount(mounts, "/var/home/x")
    assert (var.point, home.point) == ("/var", "/var/home")
    assert mount_key(var) == mount_key(home)
    assert find_mount(mounts, "/mnt/Spiele neu/a").source == "/dev/sdb1"
    assert find_mount(mounts, "/mnt/window").point == "/"
    if os.path.realpath("/var") == "/var":
        assert mount_key(home) in LinuxDisks(MOUNTS).system_keys


def test_buffers():
    c = Config()
    assert c.buffer_for(100 * GB, False) == 10 * GB
    assert c.buffer_for(1000 * GB, False) == 20 * GB
    assert c.buffer_for(100 * GB, True) == 15 * GB
    assert c.buffer_for(1000 * GB, True) == 40 * GB


def test_config(tmp_path):
    file = tmp_path / "c.toml"
    file.write_text("[buffer]\npercent = 7.5\n[cleanup]\ndays = 30\n[planner]\nexclude_appids=[1]")
    c = load_config(file)
    assert (c.buffer_percent, c.cleanup_days, c.exclude_appids) == (7.5, 30, [1])
    for bad in ("[buffer]\nprozent = 1", "[buffer]\npercent = -1", "[buffer]\npercent = true", "x = 1", "["):
        file.write_text(bad)
        with pytest.raises(ConfigError):
            load_config(file)
