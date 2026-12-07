# Start file of the ZIP. Must stay readable for old Python versions.
import os
import sys

if sys.version_info < (3, 11):
    sys.exit("Steam Tetris braucht Python 3.11 oder neuer, gefunden: %d.%d" % sys.version_info[:2])

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))

from steam_tetris.cli import main  # noqa: E402

sys.exit(main())
