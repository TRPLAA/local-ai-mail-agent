"""Точка входа: python -m mail_agent."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from mail_agent import APP_NAME, __version__


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=APP_NAME)
    parser.add_argument("--version", action="store_true", help="Показать версию")
    parser.add_argument("--smoke", action="store_true", help="Проверить запуск GUI без рабочего стола")
    parser.add_argument("--cwd", default="", help="Рабочий каталог проекта для автозапуска")
    args = parser.parse_args(argv)

    project_root = Path(args.cwd) if args.cwd else Path(__file__).resolve().parents[2]
    src_dir = project_root / "src"
    if src_dir.exists():
        sys.path.insert(0, str(src_dir))
        os.chdir(project_root)

    if args.version:
        print(f"{APP_NAME} {__version__}")
        return 0
    if args.smoke:
        from mail_agent.gui.app import smoke_start

        return smoke_start()

    from mail_agent.gui.app import run_app

    return run_app()


if __name__ == "__main__":
    sys.exit(main())
