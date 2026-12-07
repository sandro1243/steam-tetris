"""Starting, stopping and observing the Steam client."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .config import Config
from .errors import SteamControlError

PROCESS_NAMES = {"steam", "steam.sh", "steamwebhelper"}
POLL = 0.5


def original_environment() -> dict[str, str]:
    """The environment without the changes a PyInstaller binary makes."""
    env = dict(os.environ)
    if not getattr(sys, "frozen", False):
        return env
    for name in ("LD_LIBRARY_PATH", "LIBPATH"):
        original = env.pop(name + "_ORIG", None)
        env.pop(name, None)
        if original is not None:
            env[name] = original
    return {key: value for key, value in env.items() if not key.startswith(("_PYI_", "_MEIPASS"))}


def linux_processes(proc: str = "/proc"):
    """(name, command line) of the user's own living processes."""
    for pid in os.listdir(proc):
        if not pid.isdigit():
            continue
        folder = os.path.join(proc, pid)
        try:
            if os.stat(folder).st_uid != os.getuid():
                continue
            with open(os.path.join(folder, "stat"), "rb") as handle:
                text = handle.read()
            with open(os.path.join(folder, "cmdline"), "rb") as handle:
                cmdline = handle.read()
        except OSError:
            continue
        name = text[text.index(b"(") + 1:text.rindex(b")")].decode(errors="replace")
        if text[text.rindex(b")") + 2:text.rindex(b")") + 3] not in (b"Z", b"X"):
            yield name, cmdline


class Steam:
    def __init__(self, root: Path, config: Config):
        self.root = root
        self.config = config

    def command(self) -> list[str]:
        if self.config.steam_command:
            return list(self.config.steam_command)
        if sys.platform == "win32":
            return [str(self.root / "steam.exe")]
        found = shutil.which("steam")
        return [found or str(self.root / "steam.sh")]

    def _launch(self, *arguments: str) -> None:
        options: dict = {}
        if sys.platform == "win32":
            options["creationflags"] = (
                subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
        else:
            options["start_new_session"] = True
        try:
            subprocess.Popen(
                [*self.command(), *arguments], env=original_environment(), cwd=Path.home(),
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                **options)
        except OSError as error:
            raise SteamControlError(f"Steam lässt sich nicht aufrufen: {error}") from error

    def is_running(self) -> bool:
        if sys.platform == "win32":
            try:
                output = subprocess.run(
                    ["tasklist", "/FI", "IMAGENAME eq steam.exe", "/FO", "CSV", "/NH"],
                    capture_output=True, check=True).stdout
            except (OSError, subprocess.SubprocessError) as error:
                raise SteamControlError(f"Nicht feststellbar, ob Steam läuft: {error}") from error
            return b"steam.exe" in output.lower()
        return any(name in PROCESS_NAMES for name, _ in linux_processes())

    def game_running(self) -> bool:
        if sys.platform == "win32":
            import winreg

            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                    return bool(winreg.QueryValueEx(key, "RunningAppID")[0])
            except OSError:
                return False
        # Steam starts every game below a "reaper SteamLaunch AppId=..." process.
        return any(b"\0SteamLaunch\0" in cmdline for _, cmdline in linux_processes())

    def shutdown(self) -> None:
        """Ask Steam to quit and wait for it. Never kills anything."""
        if self.game_running():
            raise SteamControlError("Es läuft noch ein Spiel. Bitte zuerst beenden.")
        if not self.is_running():
            return
        self._launch("-shutdown")
        deadline = time.monotonic() + self.config.shutdown_timeout
        quiet = 0
        while quiet < 3:
            if time.monotonic() > deadline:
                raise SteamControlError("Steam hat sich nicht beendet. Bitte von Hand schließen.")
            time.sleep(POLL)
            quiet = 0 if self.is_running() else quiet + 1

    def start(self) -> None:
        self._launch()

    def uninstall(self, appid: int, manifest: Path) -> bool:
        """Open Steam's uninstall dialog; True once the manifest is gone."""
        self._launch(f"steam://uninstall/{appid}")
        deadline = time.monotonic() + self.config.uninstall_timeout
        while time.monotonic() < deadline:
            # A missing folder means an unplugged disk, not success.
            if manifest.parent.is_dir() and not manifest.exists():
                return True
            time.sleep(POLL)
        return False
