"""Looking at, copying and deleting directory trees without following links."""

from __future__ import annotations

import ctypes
import hashlib
import os
import shutil
import stat
import sys
from dataclasses import dataclass
from typing import Callable

from .errors import MoveError

WINDOWS = sys.platform == "win32"
BLOCK = 4096
CHUNK = 4 * 1024 * 1024


def long_path(path) -> str:
    """Absolute path; on Windows with the prefix that lifts the 260 char limit."""
    text = os.path.abspath(path)
    if WINDOWS and not text.startswith("\\\\"):
        text = "\\\\?\\" + text
    return text


@dataclass(frozen=True)
class Snapshot:
    # (relative path, kind, size or 0, link target) sorted by path
    entries: tuple[tuple[str, str, int, str], ...]
    size: int
    files: int
    symlinks: int
    digest: str  # additionally covers file modification times


def snapshot(root) -> Snapshot:
    """Record a file or directory tree. Raises MoveError for special files."""
    root = long_path(root)
    device = os.lstat(root).st_dev
    entries = []
    digest = hashlib.sha256()
    size = files = links = 0

    stack = [("", root)]
    found = []
    while stack:
        rel, path = stack.pop()
        info = os.lstat(path)
        mode = info.st_mode
        if stat.S_ISLNK(mode):
            found.append((rel, "l", 0, os.readlink(path), 0))
        elif WINDOWS and getattr(info, "st_reparse_tag", 0) in (
            stat.IO_REPARSE_TAG_MOUNT_POINT,
        ):
            raise MoveError(f"Enthält eine Verknüpfung (Junction): {path}")
        elif info.st_dev != device:
            raise MoveError(f"Enthält ein anderes Dateisystem oder Subvolume: {path}")
        elif stat.S_ISDIR(mode):
            found.append((rel, "d", 0, "", 0))
            for name in os.listdir(path):
                stack.append((rel + "/" + name if rel else name, os.path.join(path, name)))
        elif stat.S_ISREG(mode):
            found.append((rel, "f", info.st_size, "", info.st_mtime_ns))
        else:
            raise MoveError(f"Enthält eine Spezialdatei: {path}")
    for rel, kind, length, link, mtime in sorted(found):
        entries.append((rel, kind, length, link))
        digest.update(os.fsencode(rel) + b"\0" + kind.encode() + os.fsencode(link))
        digest.update(f"\0{length}\0{mtime}\n".encode())
        size += (length + BLOCK - 1) // BLOCK * BLOCK if kind == "f" else BLOCK
        files += kind == "f"
        links += kind == "l"
    return Snapshot(tuple(entries), size, files, links, digest.hexdigest())


def copy_tree(source, target, progress: Callable[[int], None] = lambda n: None) -> None:
    """Copy a file, symlink or directory. Never overwrites, never follows links."""
    _copy(long_path(source), long_path(target), progress)


def _copy(source: str, target: str, progress) -> None:
    mode = os.lstat(source).st_mode
    if stat.S_ISLNK(mode):
        if WINDOWS:
            raise MoveError(f"Symlinks werden unter Windows nicht kopiert: {source}")
        os.symlink(os.readlink(source), target)
        shutil.copystat(source, target, follow_symlinks=False)
    elif stat.S_ISDIR(mode):
        os.mkdir(target, 0o700)
        for name in sorted(os.listdir(source)):
            _copy(os.path.join(source, name), os.path.join(target, name), progress)
        shutil.copystat(source, target)
    elif stat.S_ISREG(mode):
        with open(source, "rb") as reader, open(target, "xb") as writer:
            while chunk := reader.read(CHUNK):
                writer.write(chunk)
                progress(len(chunk))
            if WINDOWS:
                writer.flush()
                os.fsync(writer.fileno())
        shutil.copystat(source, target)
    else:
        raise MoveError(f"Enthält eine Spezialdatei: {source}")


def remove_tree(path) -> None:
    """Delete a tree we own, including read-only parts."""
    path = long_path(path)
    if not os.path.lexists(path):
        return
    if os.path.islink(path) or not os.path.isdir(path):
        make_writable(path)
        os.unlink(path)
        return
    try:
        shutil.rmtree(path)
        return
    except PermissionError:
        pass
    make_writable(path)
    for folder, subfolders, names in os.walk(path):
        for name in subfolders + (names if WINDOWS else []):
            make_writable(os.path.join(folder, name))
    shutil.rmtree(path)


def make_writable(path) -> None:
    mode = os.lstat(path).st_mode
    if not stat.S_ISLNK(mode) and not mode & stat.S_IWUSR:
        os.chmod(path, stat.S_IMODE(mode) | (stat.S_IRWXU if stat.S_ISDIR(mode) else stat.S_IWUSR))


def sync_dir(path) -> None:
    """Make renames in a directory durable (POSIX only)."""
    if WINDOWS:
        return
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    except OSError as error:
        import errno

        # Some FUSE file systems do not support fsync on directories.
        if error.errno not in (errno.EINVAL, errno.ENOTSUP, errno.ENOSYS):
            raise
    finally:
        os.close(fd)


def sync_filesystem(path) -> None:
    """Flush everything below path to the device and report write errors."""
    if WINDOWS:
        return  # files are flushed one by one while copying
    try:
        syncfs = ctypes.CDLL(None, use_errno=True).syncfs
    except (OSError, AttributeError):
        os.sync()
        return
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        if syncfs(fd) != 0:
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code), str(path))
    finally:
        os.close(fd)
