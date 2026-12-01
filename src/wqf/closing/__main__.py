"""Permite executar o fechamento via `python -m wqf.closing`."""

import sys

from wqf.closing.cli import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
