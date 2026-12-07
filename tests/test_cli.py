import os
import subprocess
import sys
import time

import pytest
from conftest import tree

from steam_tetris import cli
from steam_tetris.config import GB
from steam_tetris.steam import Steam

posix = pytest.mark.skipif(sys.platform == "win32", reason="POSIX")
KB = 1024


@pytest.fixture
def run(world, tmp_path, monkeypatch, capsys):
    state = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    monkeypatch.setenv("LOCALAPPDATA", str(state))
    monkeypatch.setattr(cli, "default_disks", lambda: world.disks)
    monkeypatch.setattr(cli, "load_config", lambda *a, **k: world.config)
    monkeypatch.setattr("builtins.input", lambda q: next(run.answers))
    monkeypatch.setattr(cli.signal, "signal", lambda *a: None)

    def run(*args, answers=()):
        run.answers = iter(answers)
        code = cli.main(list(args))
        out = capsys.readouterr()
        return code, out.out + out.err
    return run


class FakeSteam:
    running = True
    log = []

    def __init__(self, *a):
        pass

    def is_running(self):
        return FakeSteam.running

    def shutdown(self):
        FakeSteam.log.append("stop")
        FakeSteam.running = False

    def start(self):
        FakeSteam.log.append("start")
        FakeSteam.running = True

    def uninstall(self, appid, manifest):
        FakeSteam.log.append(f"uninstall {appid}")
        if FakeSteam.confirmed:
            manifest.unlink()
        return FakeSteam.confirmed


@pytest.fixture
def steam(monkeypatch):
    FakeSteam.running, FakeSteam.log, FakeSteam.confirmed = True, [], True
    monkeypatch.setattr(cli, "Steam", FakeSteam)
    return FakeSteam


@pytest.fixture
def two(world):
    """Disk 1 has 5 KB room, disk 2 plenty; sizes are tiny, buffers off."""
    c = world.config
    c.buffer_percent = c.system_buffer_percent = 0
    c.min_gain_gb = c.move_penalty_gb = 0
    c.min_gain_percent = 10
    world.disks.set(world.libraries[0], total=1000 * KB, free=100 * KB)
    b = world.add_library("B", total=1000 * KB, free=90 * KB)
    world.add_game(world.libraries[0], 10, name="Spiel\x1b[31m")
    return world.libraries[0], b


def test_dry_run_changes_nothing(world, run, two, tmp_path):
    before = tree(tmp_path)
    for args in (["status"], ["plan", "0,000105"], ["optimize"], ["cleanup"]):
        code, out = run(*args)
        assert code == 0, out
        assert "\x1b" not in out
    assert "Plan: 1 Verschiebung" in run("plan", "0,000105")[1]
    assert tree(tmp_path) == before


def test_apply_moves_and_restarts_steam(world, run, two, steam):
    code, out = run("plan", "0,000105", "--disk", "1", "--apply", answers=["j"])
    assert code == 0, out
    assert (two[1] / "steamapps/appmanifest_10.acf").exists()
    assert not (two[0] / "steamapps/common/game10").exists()
    assert steam.log == ["stop", "start"]


def test_apply_needs_confirmation(world, run, two, steam, tmp_path):
    before = tree(world.base)
    assert run("optimize", "--apply", answers=["", "", ""])[0] in (0, 1)
    code, _ = run("plan", "0,000105", "--disk", "1", "--apply", answers=["n"])
    assert code == 1 and steam.log == [] and tree(world.base) == before


def test_steam_restarts_after_an_error(world, run, two, steam, monkeypatch):
    def fail(*a):
        raise OSError("kaputt")
    monkeypatch.setattr("steam_tetris.mover.copy_tree", fail)
    code, out = run("plan", "0,000105", "--disk", "1", "--apply", answers=["j"])
    assert code == 1 and "kaputt" in out and steam.log == ["stop", "start"]
    assert (two[0] / "steamapps/appmanifest_10.acf").exists()


def test_impossible(run, two):
    code, out = run("plan", "500")
    assert code == 1 and "es fehlen" in out


def test_cleanup(world, run, steam):
    lib = world.libraries[0]
    now = time.time()
    world.add_game(lib, 1, name="Alt", size=5 * GB, played=int(now - 100 * 86400), compat=True)
    world.add_game(lib, 2, name="Neu", size=5 * GB, played=int(now - 80 * 86400))
    world.add_game(lib, 3, name="Nie", size=2 * GB)
    code, out = run("cleanup")
    assert "Alt" in out and "Neu" not in out and "Nie gespielt oder unbekannt" in out
    assert "Neu" in run("cleanup", "--days", "70")[1]
    assert steam.log == []
    compat = lib / "steamapps/compatdata/1"
    code, out = run("cleanup", "--apply", answers=["1", "j", "j"])  # "j" is not enough
    assert code == 0 and steam.log == ["uninstall 1"] and compat.exists()
    assert (lib / "steamapps/common/game1").exists()  # files are Steam's business
    assert str(compat) in run("cleanup")[1]
    steam.confirmed = False
    code, out = run("cleanup", "--apply", answers=["1", "j"])
    assert code == 1 and "nicht deinstalliert" in out


def test_cleanup_deletes_compatdata_on_explicit_request(world, run, steam):
    lib = world.libraries[0]
    world.add_game(lib, 1, compat=True)
    run("cleanup", "--apply", answers=["1", "j", "löschen"])
    assert not (lib / "steamapps/compatdata/1").exists() and os.path.exists(world.base)


def test_parse_numbers():
    assert cli.parse_numbers("1, 3-5 3", 5) == [1, 3, 4, 5]
    assert cli.parse_numbers("", 5) == []
    for bad in ("0", "6", "a", "3-1", "-2", "1-"):
        assert cli.parse_numbers(bad, 5) in (None, [1])


@posix
def test_real_processes(tmp_path, world):
    """A fake `steam` that really runs and obeys -shutdown."""
    script = tmp_path / "steam"
    script.write_text(f"""#!/bin/bash
cd {tmp_path}
if [ "$1" = -shutdown ]; then touch stop; exit; fi
echo "start $1" >> log
while [ ! -e stop ]; do sleep 0.1; done
rm stop
""")
    script.chmod(0o755)
    world.config.steam_command = [str(script)]
    steam = Steam(world.libraries[0], world.config)
    if steam.is_running():
        pytest.skip("echtes Steam läuft")
    steam.start()
    deadline = time.time() + 5
    while not steam.is_running() and time.time() < deadline:
        time.sleep(0.05)
    assert steam.is_running()
    steam.shutdown()
    assert not steam.is_running()
    game = subprocess.Popen(["bash", "-c", "sleep 5; :", "reaper", "SteamLaunch", "AppId=1"])
    try:
        time.sleep(0.2)
        with pytest.raises(Exception, match="Spiel"):
            steam.shutdown()
    finally:
        game.kill()
        game.wait()
