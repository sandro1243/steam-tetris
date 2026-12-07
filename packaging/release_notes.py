"""Print the CHANGELOG section of a tag; fail if tag and version disagree."""

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
version = sys.argv[1].removeprefix("v")
code = (ROOT / "src" / "steam_tetris" / "__init__.py").read_text(encoding="utf-8")
if f'__version__ = "{version}"' not in code:
    sys.exit(f"Tag {version} does not match __version__")
text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
match = re.search(rf"^## {re.escape(version)}\b[^\n]*\n(.*?)(?=^## |\Z)", text, re.M | re.S)
if not match:
    sys.exit(f"No CHANGELOG section for {version}")
print(match.group(1).strip())
