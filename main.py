"""SwipeTune entry point.

    python main.py [--data-dir PATH] [--debug]
"""

import sys

from swipetune.core.application import run

if __name__ == "__main__":
    sys.exit(run())
