"""Очистка локальных данных агента: база, журнал, пароли и автозапуск."""

from __future__ import annotations

import shutil
from pathlib import Path

from mail_agent.autostart import AutostartManager
from mail_agent.paths import user_data_dir
from mail_agent.secrets_store import SecretStore
from mail_agent.storage import Storage


def clear_user_data(
    storage: Storage,
    secrets: SecretStore,
    autostart: AutostartManager | None = None,
    data_dir: Path | None = None,
) -> Path:
    target = Path(data_dir) if data_dir else user_data_dir()
    for account in storage.list_accounts():
        secrets.delete_password(account.id)
    storage.close()
    if target.exists():
        for item in target.iterdir():
            if item.is_dir():
                shutil.rmtree(item)
            else:
                item.unlink()
    target.mkdir(parents=True, exist_ok=True)
    if autostart:
        autostart.disable()
    return target
