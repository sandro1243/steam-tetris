import os
import sys
from pathlib import Path

import pytest
import vdf

from steam_tetris.config import GB, Config
from steam_tetris.model import DiskInfo
from steam_tetris.scan import scan

WINDOWS = sys.platform == "win32"


class FakeDisks:
    """Every library folder is a disk of its own, unless told otherwise."""

    def __init__(self):
        self.infos = {}

    def set(self, library: Path, **values):
        defaults = dict(key=str(library), label=str(library), fstype="ext4", total=100 * GB, free=50 * GB)
        self.infos[os.path.realpath(library)] = DiskInfo(**{**defaults, **values})

    def identify(self, path):
        return self.infos[os.path.realpath(Path(path).parent)]


class World:
    def __init__(self, base: Path):
        self.base = base
        self.disks = FakeDisks()
        self.config = Config()
        self.libraries = []
        self.add_library("Steam")
        self.config.steam_path = str(self.libraries[0])

    def add_library(self, name, **disk):
        path = self.base / name
        (path / "steamapps" / "common").mkdir(parents=True)
        self.libraries.append(path)
        self.disks.set(path, **disk)
        (self.libraries[0] / "steamapps" / "libraryfolders.vdf").write_text(vdf.dumps(
            {"libraryfolders": {str(i): {"path": str(p)} for i, p in enumerate(self.libraries)}},
            pretty=True), encoding="utf-8")
        return path

    def add_game(self, library, appid, name=None, installdir=None, size=0, played=0, flags=4,
                 files=True, compat=False):
        apps = library / "steamapps"
        name = name or f"Game {appid}"
        installdir = installdir or f"game{appid}"
        (apps / f"appmanifest_{appid}.acf").write_text(
            vdf.dumps({"AppState": {
                "appid": str(appid), "name": name, "installdir": installdir, "StateFlags": str(flags),
                "SizeOnDisk": str(size), "LastPlayed": str(played)}}, pretty=True), encoding="utf-8")
        if files:
            data = apps / "common" / installdir / "data"
            data.mkdir(parents=True)
            (data / "big.bin").write_bytes(bytes(range(256)) * 40)
            (data / "empty").write_bytes(b"")
            (data.parent / "leerer Ordner").mkdir()
        if compat:
            pfx = apps / "compatdata" / str(appid) / "pfx"
            (pfx / "dosdevices").mkdir(parents=True)
            (pfx / "drive_c").mkdir()
            (pfx / "drive_c" / "save.dat").write_bytes(b"precious")
            if not WINDOWS:
                (pfx / "dosdevices" / "z:").symlink_to("/")
                (pfx / "dosdevices" / "c:").symlink_to("../drive_c")
                (pfx / "dangling").symlink_to("nowhere")

    def add_workshop(self, library, appid):
        content = library / "steamapps" / "workshop" / "content" / str(appid) / "1"
        content.mkdir(parents=True)
        (content / "mod").write_text("mod")
        (library / "steamapps" / "workshop" / f"appworkshop_{appid}.acf").write_text("ws")

    def scan(self):
        return scan(self.config, self.disks)


@pytest.fixture
def world(tmp_path):
    # Resolved, because temporary folders on Windows may be 8.3 short names.
    return World(tmp_path.resolve() / "welt")


def tree(root: Path) -> dict:
    """Everything below root, without following links."""
    result = {}
    for folder, dirs, files in os.walk(root):
        for name in dirs + files:
            path = os.path.join(folder, name)
            rel = os.path.relpath(path, root).replace(os.sep, "/")
            if os.path.islink(path):
                result[rel] = ("l", os.readlink(path))
            elif os.path.isdir(path):
                result[rel] = ("d",)
            else:
                result[rel] = ("f", Path(path).read_bytes())
    return result
