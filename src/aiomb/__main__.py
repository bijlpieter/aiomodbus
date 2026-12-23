"""Allows running the command line interface with `python -m aiomb`."""

import sys

from aiomb.cli import main

if __name__ == "__main__":
    sys.exit(main())
