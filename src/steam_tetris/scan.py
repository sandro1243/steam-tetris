"""Reading Steam's files: libraries, games, last played dates."""

from __future__ import annotations

import os
import re
import stat
import sys
from pathlib import Path

import vdf

from .config import Config
from .errors import MoveError, SteamNotFound
from .model import Disk, Game, Inventory, Library, Reason
from .tree import snapshot

FULLY_INSTALLED = 4
TOOL_APPIDS = {228980, 250820}  # redistributables; SteamVR (needs file capabilities)
TOOL_NAME = re.compile(
    r"^(Proton (\d|Experimental|Hotfix|Next|EasyAntiCheat|BattlEye)|Steam Linux Runtime"
    r"|Steamworks (Common|SDK) Redist)")
MANIFEST = re.compile(r"^appmanifest_(\d+)\.acf$", re.IGNORECASE)
EARLIEST_PLAYED = 1_000_000_000  # Steam writes 0 or 86400 for "unknown"


def ci_get(data, *keys):
    """Walk nested dicts ignoring upper/lower case, as Steam does."""
    for key in keys:
        if not isinstance(data, dict):
            return None
        if key in data:
            data = data[key]
            continue
        for candidate in data:
            if candidate.lower() == key.lower():
                data = data[candidate]
                break
        else:
            return None
    return data


def load_vdf(path: Path) -> dict:
    """Parse a VDF/ACF file; raises ValueError or OSError."""
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    try:
        return vdf.loads(text)
    except Exception as error:  # the library raises several types on broken input
        raise ValueError(str(error)) from error


def to_int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def steam_candidates() -> list[Path]:
    if sys.platform == "win32":
        import winreg

        found = []
        for hive, key, name in (
            (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
        ):
            try:
                with winreg.OpenKey(hive, key) as handle:
                    found.append(Path(winreg.QueryValueEx(handle, name)[0]))
            except OSError:
                pass
        return found
    home = Path.home()
    data = Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share")
    return list(dict.fromkeys((
        data / "Steam", home / ".local/share/Steam", home / ".steam/steam", home / ".steam/root")))


def find_steam(config: Config) -> Path:
    candidates = [Path(config.steam_path).expanduser()] if config.steam_path else steam_candidates()
    for path in candidates:
        if steamapps_of(path):
            return Path(os.path.realpath(path))
    where = "\n".join(f"  {path}" for path in candidates)
    raise SteamNotFound(f"Steam wurde nicht gefunden. Gesucht in:\n{where}")


def steamapps_of(library: Path) -> Path | None:
    for name in ("steamapps", "SteamApps"):
        if (library / name).is_dir():
            return library / name
    return None


def library_paths(steam_root: Path, warnings: list[str]) -> list[str]:
    """All configured library folders, the Steam folder itself first."""
    paths = [str(steam_root)]
    steamapps = steamapps_of(steam_root)
    for file in (steamapps / "libraryfolders.vdf", steam_root / "config" / "libraryfolders.vdf"):
        try:
            folders = ci_get(load_vdf(file), "libraryfolders")
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as error:
            warnings.append(f"{file} ist nicht lesbar: {error}")
            continue
        for key, value in (folders or {}).items():
            if key.isdigit():
                # Old format: "1" "/path", new format: "1" { "path" "/path" }
                path = value if isinstance(value, str) else ci_get(value, "path")
                if isinstance(path, str) and path:
                    paths.append(path)
        break
    return paths


def valid_installdir(name: str) -> bool:
    if not name or name in (".", "..") or any(c in name for c in "/\\\0"):
        return False
    return not (sys.platform == "win32" and (":" in name or name != name.rstrip(". ")))


def game_parts(appid: int, installdir: str) -> list[tuple[str, tuple[str, ...]]]:
    """Everything that moves with a game: (kind, path below steamapps)."""
    return [
        ("common", ("common", installdir)),
        ("compatdata", ("compatdata", str(appid))),
        ("workshop", ("workshop", "content", str(appid))),
        ("workshop_manifest", ("workshop", f"appworkshop_{appid}.acf")),
    ]


def library_problem(steamapps: Path) -> str | None:
    """Reason why nothing may be moved into or out of this library."""
    if not os.access(steamapps, os.W_OK | os.X_OK):
        return "nicht beschreibbar"
    device = os.stat(steamapps).st_dev
    for parts in (("common",), ("compatdata",), ("workshop",), ("workshop", "content")):
        folder = steamapps.joinpath(*parts)
        try:
            info = os.lstat(folder)
        except FileNotFoundError:
            continue
        if not stat.S_ISDIR(info.st_mode) or info.st_dev != device:
            return f"{'/'.join(parts)} ist ein Link oder liegt auf einem anderen Dateisystem"
        if not os.access(folder, os.W_OK | os.X_OK):
            return f"{'/'.join(parts)} ist nicht beschreibbar"
    return None


def read_last_played(steam_root: Path, warnings: list[str]) -> dict[int, int]:
    """App ID -> last played according to all local Steam accounts."""
    result: dict[int, int] = {}
    for file in sorted((steam_root / "userdata").glob("*/config/localconfig.vdf")):
        try:
            apps = ci_get(load_vdf(file), "UserLocalConfigStore", "Software", "Valve", "Steam", "apps")
        except (OSError, ValueError) as error:
            warnings.append(f"{file} ist nicht lesbar: {error}")
            continue
        for appid, values in (apps or {}).items():
            played = to_int(ci_get(values, "LastPlayed"))
            if appid.isdigit() and played >= EARLIEST_PLAYED:
                result[int(appid)] = max(played, result.get(int(appid), 0))
    return result


def read_game(manifest: Path, library: Library, played: dict[int, int]) -> Game:
    """Read one app manifest; raises ValueError or OSError."""
    state = ci_get(load_vdf(manifest), "AppState")
    appid = int(MANIFEST.match(manifest.name).group(1))
    if not isinstance(state, dict) or to_int(ci_get(state, "appid"), -1) != appid:
        raise ValueError("App-ID passt nicht zum Dateinamen")
    last = to_int(ci_get(state, "LastPlayed"))
    if last < EARLIEST_PLAYED:
        last = played.get(appid, 0)
    installdir = ci_get(state, "installdir")
    return Game(
        appid=appid,
        name=str(ci_get(state, "name") or f"App {appid}"),
        installdir=installdir if isinstance(installdir, str) else "",
        size_on_disk=max(0, to_int(ci_get(state, "SizeOnDisk"))),
        last_played=last or None,
        state_flags=to_int(ci_get(state, "StateFlags")),
        manifest=manifest,
        library=library,
    )


def block_reason(game: Game, config: Config) -> Reason | None:
    """Why this game must stay where it is, looking at the game alone."""
    if not valid_installdir(game.installdir):
        return Reason.BAD_INSTALLDIR
    steamapps = game.library.steamapps
    folder = steamapps / "common" / game.installdir
    game.is_tool = (
        game.appid in TOOL_APPIDS
        or bool(TOOL_NAME.match(game.name))
        or (folder / "toolmanifest.vdf").is_file()
    )
    if game.is_tool:
        return Reason.TOOL
    if game.appid in config.exclude_appids:
        return Reason.EXCLUDED
    if game.library.problem:
        return Reason.LIBRARY
    if game.state_flags != FULLY_INSTALLED:
        return Reason.STATE
    device = os.stat(steamapps).st_dev
    if game.manifest.is_symlink():
        return Reason.LINKED
    for kind, parts in game_parts(game.appid, game.installdir):
        try:
            info = os.lstat(steamapps.joinpath(*parts))
        except FileNotFoundError:
            if kind == "common":
                return Reason.MISSING_FILES
            continue
        expected = stat.S_ISREG if kind == "workshop_manifest" else stat.S_ISDIR
        if not expected(info.st_mode) or info.st_dev != device:
            return Reason.LINKED
    return None


def scan(config: Config, probe) -> Inventory:
    root = find_steam(config)
    inventory = Inventory(root, [], [])
    disks: dict[str, Disk] = {}
    seen: set[str] = set()
    folders: dict[tuple[int, int], Path] = {}  # identity of steamapps -> library
    for text in library_paths(root, inventory.warnings):
        real = os.path.normcase(os.path.realpath(text))
        if real in seen:
            continue
        seen.add(real)
        path = Path(os.path.realpath(text))
        try:
            steamapps = steamapps_of(path)
            info = probe.identify(steamapps) if steamapps else None
            status = os.stat(steamapps) if steamapps else None
        except OSError:
            info = None
        if info is None:
            inventory.missing_libraries.append(text)
            continue
        # The same folder under two paths, e.g. a disk that is mounted twice.
        identity = (status.st_dev, status.st_ino)
        if identity in folders:
            inventory.warnings.append(
                f"{path} ist dieselbe Bibliothek wie {folders[identity]}, wird nur einmal gezählt")
            continue
        if status.st_ino:
            folders[identity] = path
        if info.key not in disks:
            disks[info.key] = Disk(
                len(disks) + 1, info, config.buffer_for(info.total, info.system))
        disk = disks[info.key]
        library = Library(path, Path(os.path.realpath(steamapps)), disk)
        library.problem = library_problem(library.steamapps)
        disk.libraries.append(library)
        inventory.libraries.append(library)
    inventory.disks = list(disks.values())

    played = read_last_played(root, inventory.warnings)
    for library in inventory.libraries:
        for manifest in sorted(library.steamapps.iterdir()):
            if not MANIFEST.match(manifest.name):
                continue
            try:
                game = read_game(manifest, library, played)
            except (OSError, ValueError) as error:
                inventory.warnings.append(f"{manifest} ist nicht lesbar: {error}")
                continue
            game.blocked = block_reason(game, config)
            library.games.append(game)

    by_dir: dict[str, list[Game]] = {}
    by_id: dict[int, list[Game]] = {}
    for game in inventory.games:
        by_dir.setdefault(game.installdir.casefold(), []).append(game)
        by_id.setdefault(game.appid, []).append(game)
    for groups, reason in ((by_id, Reason.DUPLICATE), (by_dir, Reason.SHARED_INSTALLDIR)):
        for group in groups.values():
            if len(group) > 1:
                for game in group:
                    game.blocked = game.blocked or reason
    return inventory


def measure(game: Game) -> None:
    """Determine how many bytes really travel with a movable game."""
    if game.blocked:
        return
    game.move_bytes, game.has_symlinks = 0, False
    try:
        for _, parts in game_parts(game.appid, game.installdir):
            path = game.library.steamapps.joinpath(*parts)
            if os.path.lexists(path):
                shot = snapshot(path)
                game.move_bytes += shot.size
                game.has_symlinks |= shot.symlinks > 0
    except (OSError, MoveError):
        game.blocked = Reason.UNREADABLE


def target_reason(game: Game, target: Library) -> Reason | None:
    """Why this game cannot go to that library."""
    if target.problem or not target.disk.info.usable_target:
        return Reason.LIBRARY
    steamapps = target.steamapps
    if os.path.lexists(steamapps / "compatdata" / str(game.appid)):
        return Reason.TARGET_COMPATDATA
    if os.path.lexists(steamapps / game.manifest.name):
        return Reason.TARGET_EXISTS
    for kind, parts in game_parts(game.appid, game.installdir):
        if os.path.lexists(steamapps.joinpath(*parts)):
            return Reason.TARGET_EXISTS
        if kind == "common":
            try:
                names = os.listdir(steamapps / "common")
            except FileNotFoundError:
                names = []
            if game.installdir.casefold() in {name.casefold() for name in names}:
                return Reason.TARGET_EXISTS
    if not target.disk.info.symlinks:
        compat = game.library.steamapps / "compatdata" / str(game.appid)
        if game.has_symlinks or os.path.lexists(compat):
            return Reason.TARGET_NO_SYMLINKS
    return None
