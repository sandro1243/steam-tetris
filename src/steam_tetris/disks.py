"""Which disk does a path live on? Libraries sharing free space share a disk."""

from __future__ import annotations

import os
import re
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path

from .model import DiskInfo

# File systems (on Linux) without dependable symlinks and Unix permissions.
NO_SYMLINKS = {
    "ntfs", "ntfs3", "fuseblk", "exfat", "vfat", "msdos", "cifs", "smb3", "9p", "hfsplus", "udf",
}
# 4 GB file size limit: never a target.
NO_TARGET = {"vfat", "msdos"}
# Pooled file systems: one source, many mounts with different device numbers.
SHARED_SOURCE = {"btrfs", "bcachefs"}
# Places that belong to the operating system ("/" alone is an overlay on ostree systems).
SYSTEM_PATHS = ("/", "/usr", "/etc", "/var", "/sysroot")


@dataclass(frozen=True)
class Mount:
    device: str
    point: str
    fstype: str
    source: str


def _unescape(text: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), text)


def parse_mountinfo(text: str) -> list[Mount]:
    mounts = []
    for line in text.splitlines():
        left, separator, right = line.partition(" - ")
        fields, tail = left.split(" "), right.split(" ")
        if separator and len(fields) >= 5 and len(tail) >= 2:
            point = os.fsdecode(_unescape(fields[4]).encode("latin-1", "replace")) if (
                fields[4].isascii()) else _unescape(fields[4])
            mounts.append(Mount(fields[2], point, tail[0], _unescape(tail[1])))
    return mounts


def find_mount(mounts: list[Mount], path: str) -> Mount | None:
    best = None
    for mount in mounts:
        prefix = mount.point.rstrip("/") + "/"
        if (path + "/").startswith(prefix):
            # Later mounts cover earlier ones on the same point.
            if best is None or len(mount.point) >= len(best.point):
                best = mount
    return best


def mount_key(mount: Mount) -> str:
    if mount.fstype in SHARED_SOURCE:
        source = mount.source
        return f"{mount.fstype}:{os.path.realpath(source) if source.startswith('/') else source}"
    if mount.fstype == "zfs":
        return "zfs:" + mount.source.split("/")[0]
    return "dev:" + mount.device


class LinuxDisks:
    def __init__(self, mountinfo: str | None = None):
        if mountinfo is None:
            mountinfo = Path("/proc/self/mountinfo").read_text(
                encoding="utf-8", errors="surrogateescape")
        self.mounts = parse_mountinfo(mountinfo)
        found = [find_mount(self.mounts, os.path.realpath(path)) for path in SYSTEM_PATHS]
        self.system_keys = {mount_key(mount) for mount in found if mount}

    def identify(self, path: Path) -> DiskInfo:
        real = os.path.realpath(path)
        usage = shutil.disk_usage(real)
        mount = find_mount(self.mounts, real)
        if mount is None:
            return DiskInfo(f"dev:{os.stat(real).st_dev}", real, "?", usage.total, usage.free)
        key = mount_key(mount)
        return DiskInfo(
            key=key,
            label=mount.point,
            fstype=mount.fstype,
            total=usage.total,
            free=usage.free,
            system=key in self.system_keys,
            symlinks=mount.fstype not in NO_SYMLINKS and not mount.fstype.startswith("fuse"),
            usable_target=mount.fstype not in NO_TARGET,
        )


class WindowsDisks:
    def identify(self, path: Path) -> DiskInfo:
        real = os.path.realpath(path)
        usage = shutil.disk_usage(real)
        drive = os.path.splitdrive(real)[0].upper()
        system = os.environ.get("SystemDrive", "C:").upper()
        return DiskInfo(
            key=f"dev:{os.stat(real).st_dev}",
            label=drive + "\\",
            fstype="",
            total=usage.total,
            free=usage.free,
            system=drive == system,
            symlinks=True,
        )


def default_disks():
    return WindowsDisks() if sys.platform == "win32" else LinuxDisks()
