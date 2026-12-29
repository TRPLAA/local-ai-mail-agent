"""Автозапуск приложения для текущего пользователя Windows."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional, Protocol

from mail_agent import APP_ID

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


class RegistryBackend(Protocol):
    def set_value(self, name: str, value: str) -> None: ...
    def get_value(self, name: str) -> Optional[str]: ...
    def delete_value(self, name: str) -> None: ...


class MemoryRegistryBackend:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def set_value(self, name: str, value: str) -> None:
        self.values[name] = value

    def get_value(self, name: str) -> Optional[str]:
        return self.values.get(name)

    def delete_value(self, name: str) -> None:
        self.values.pop(name, None)


class WinRegBackend:
    def set_value(self, name: str, value: str) -> None:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)

    def get_value(self, name: str) -> Optional[str]:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
                value, _ = winreg.QueryValueEx(key, name)
                return str(value)
        except FileNotFoundError:
            return None

    def delete_value(self, name: str) -> None:
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, name)
        except FileNotFoundError:
            pass


def launch_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable).resolve()}"'
    python = Path(sys.executable)
    pythonw = python.with_name("pythonw.exe")
    executable = pythonw if pythonw.exists() else python
    project_root = Path(__file__).resolve().parents[2]
    return f'"{executable}" -m mail_agent --cwd "{project_root}"'


class AutostartManager:
    def __init__(self, backend: Optional[RegistryBackend] = None, value_name: str = APP_ID) -> None:
        self.backend = backend or WinRegBackend()
        self.value_name = value_name

    def is_enabled(self) -> bool:
        return bool(self.backend.get_value(self.value_name))

    def enable(self, command: Optional[str] = None) -> str:
        cmd = command or launch_command()
        self.backend.set_value(self.value_name, cmd)
        return cmd

    def disable(self) -> None:
        self.backend.delete_value(self.value_name)

    def set_enabled(self, enabled: bool) -> None:
        if enabled:
            self.enable()
        else:
            self.disable()
