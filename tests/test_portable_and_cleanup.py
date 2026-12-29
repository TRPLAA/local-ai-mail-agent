from mail_agent.autostart import AutostartManager, MemoryRegistryBackend
from mail_agent.data_cleanup import clear_user_data
from mail_agent.models import Account, Rule
from mail_agent.paths import user_data_dir
from mail_agent.secrets_store import MemorySecretBackend, SecretStore
from mail_agent.storage import Storage


def test_frozen_app_keeps_data_next_to_executable(tmp_path, monkeypatch):
    monkeypatch.delenv("MAIL_AGENT_DATA_DIR", raising=False)
    monkeypatch.setattr("mail_agent.paths.is_frozen", lambda: True)
    monkeypatch.setattr("mail_agent.paths.app_dir", lambda: tmp_path / "portable-app")

    data_dir = user_data_dir()

    assert data_dir == tmp_path / "portable-app" / "data"
    assert data_dir.exists()


def test_clear_user_data_removes_accounts_rules_passwords_and_autostart(tmp_path):
    data_dir = tmp_path / "agent-data"
    storage = Storage(data_dir / "mail_agent.sqlite3")
    secrets = SecretStore(MemorySecretBackend())
    autostart = AutostartManager(MemoryRegistryBackend())
    account = Account(id="acc-1", email="user@example.com", provider="gmail", imap_host="imap.gmail.com")
    storage.upsert_account(account)
    secrets.save_password(account.id, "app-password")
    storage.save_rule(Rule(id="r1", name="Чеки", action="receipt", enabled=True, match_from="shop.example"))
    autostart.enable("agent")
    (data_dir / "mail_agent.log").write_text("log", encoding="utf-8")

    clear_user_data(storage, secrets, autostart, data_dir=data_dir)

    fresh = Storage(data_dir / "mail_agent.sqlite3")
    assert fresh.list_accounts() == []
    assert fresh.list_rules() == []
    assert secrets.get_password(account.id) is None
    assert autostart.is_enabled() is False
    assert not (data_dir / "mail_agent.log").exists()
    fresh.close()
