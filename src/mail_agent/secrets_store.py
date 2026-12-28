"""Хранение паролей приложений в Windows Credential Manager / keyring."""

from __future__ import annotations

from typing import Optional, Protocol

from mail_agent import APP_ID


class SecretBackend(Protocol):
    def set_password(self, service: str, username: str, password: str) -> None: ...
    def get_password(self, service: str, username: str) -> Optional[str]: ...
    def delete_password(self, service: str, username: str) -> None: ...


class MemorySecretBackend:
    """Тестовое хранилище без обращения к ОС."""

    def __init__(self) -> None:
        self._data: dict[tuple[str, str], str] = {}

    def set_password(self, service: str, username: str, password: str) -> None:
        self._data[(service, username)] = password

    def get_password(self, service: str, username: str) -> Optional[str]:
        return self._data.get((service, username))

    def delete_password(self, service: str, username: str) -> None:
        self._data.pop((service, username), None)


class KeyringSecretBackend:
    def set_password(self, service: str, username: str, password: str) -> None:
        import keyring

        keyring.set_password(service, username, password)

    def get_password(self, service: str, username: str) -> Optional[str]:
        import keyring

        return keyring.get_password(service, username)

    def delete_password(self, service: str, username: str) -> None:
        import keyring

        try:
            keyring.delete_password(service, username)
        except keyring.errors.PasswordDeleteError:
            pass


class SecretStore:
    def __init__(self, backend: Optional[SecretBackend] = None, service: str = APP_ID) -> None:
        self.backend = backend or KeyringSecretBackend()
        self.service = service

    def save_password(self, account_id: str, password: str) -> None:
        if not password:
            raise ValueError("Пароль не может быть пустым")
        self.backend.set_password(self.service, account_id, password)

    def get_password(self, account_id: str) -> Optional[str]:
        return self.backend.get_password(self.service, account_id)

    def delete_password(self, account_id: str) -> None:
        self.backend.delete_password(self.service, account_id)
