"""Точка входа: python -m mail_agent."""

from __future__ import annotations

import argparse
import sys

from mail_agent import APP_NAME, __version__


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--version", action="store_true", help="Показать версию")
    args = parser.parse_args(argv)
    if args.version:
        print(f"{APP_NAME} {__version__}")
        return 0
    print(f"{APP_NAME} {__version__}: графический интерфейс будет добавлен следующим шагом.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
