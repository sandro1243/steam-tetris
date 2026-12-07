"""Build dist/steam-tetris-python.zip: the tool and its dependencies, no pip needed."""

import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    with tempfile.TemporaryDirectory() as temporary:
        folder = Path(temporary) / "steam-tetris"
        lib = folder / "lib"
        subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--no-compile",
                        "--only-binary=:all:", "--target", str(lib), *project["dependencies"]], check=True)
        for info in lib.glob("*.dist-info"):
            licenses = [f for f in info.rglob("*") if f.is_file() and f.name.upper().startswith(("LICEN", "COPYING"))]
            if not licenses:
                sys.exit(f"Keine Lizenz gefunden: {info.name}")
            for file in licenses:
                target = folder / "licenses" / info.name.removesuffix(".dist-info") / file.name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(file, target)
            shutil.rmtree(info)
        if native := [f for f in lib.rglob("*") if f.suffix in (".so", ".pyd")]:
            sys.exit(f"Nicht plattformunabhängig: {native}")
        ignore = shutil.ignore_patterns("__pycache__")
        shutil.copytree(ROOT / "src" / "steam_tetris", lib / "steam_tetris", ignore=ignore)
        shutil.copy(ROOT / "packaging" / "launcher.py", folder / "steam-tetris.py")
        (ROOT / "dist").mkdir(exist_ok=True)
        shutil.make_archive(str(ROOT / "dist" / "steam-tetris-python"), "zip", temporary, "steam-tetris")


main()
