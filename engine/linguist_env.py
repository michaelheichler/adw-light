from __future__ import annotations

import sys
from importlib import import_module
from pathlib import Path


def run(argv: list[str]) -> int:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    return import_module("lib.linguist_update").main(argv)


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
