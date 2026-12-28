"""Каталоги данных приложения вне репозитория git."""

from __future__ import annotations

import os
from pathlib import Path

from mail_agent import APP_ID


def user_data_dir() -> Path:
    override = os.environ.get("MAIL_AGENT_DATA_DIR")
    if override:
        path = Path(override)
    else:
        appdata = os.environ.get("APPDATA")
        if appdata:
            path = Path(appdata) / APP_ID
        else:
            path = Path.home() / f".{APP_ID}"
    path.mkdir(parents=True, exist_ok=True)
    return path


def config_path() -> Path:
    return user_data_dir() / "config.json"


def db_path() -> Path:
    return user_data_dir() / "mail_agent.sqlite3"


def log_path() -> Path:
    return user_data_dir() / "mail_agent.log"
