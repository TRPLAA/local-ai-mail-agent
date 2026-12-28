from mail_agent.models import Account
from email.message import EmailMessage as MimeMessage

from mail_agent.providers.imap_client import ImapMailProvider, html_to_text
from mail_agent.providers.presets import apply_preset
from mail_agent.secrets_store import MemorySecretBackend, SecretStore
from mail_agent.storage import Storage
from tests.fakes import FakeImapConnection


def test_gmail_and_yandex_presets():
    gmail = apply_preset(Account(id="1", email="a@gmail.com", provider="", imap_host=""), "gmail")
    yandex = apply_preset(Account(id="2", email="b@yandex.ru", provider="", imap_host=""), "yandex")
    assert gmail.imap_host == "imap.gmail.com"
    assert gmail.spam_folder == "[Gmail]/Spam"
    assert gmail.trash_folder == "[Gmail]/Trash"
    assert yandex.imap_host == "imap.yandex.com"
    assert yandex.spam_folder == "Spam"
    assert yandex.trash_folder == "Trash"


def test_account_roundtrip_and_password_not_in_sqlite(tmp_path):
    storage = Storage(tmp_path / "agent.sqlite3")
    secrets = SecretStore(MemorySecretBackend())
    account = apply_preset(
        Account(id="acc-1", email="user@yandex.ru", provider="", imap_host=""),
        "yandex",
    )
    storage.upsert_account(account)
    secrets.save_password(account.id, "app-password-secret")

    loaded = storage.get_account("acc-1")
    assert loaded is not None
    assert loaded.email == "user@yandex.ru"
    assert loaded.spam_folder == "Spam"
    assert secrets.get_password("acc-1") == "app-password-secret"

    raw = (tmp_path / "agent.sqlite3").read_bytes()
    assert b"app-password-secret" not in raw

    storage.delete_account("acc-1")
    secrets.delete_password("acc-1")
    assert storage.get_account("acc-1") is None
    assert secrets.get_password("acc-1") is None
    storage.close()


def test_imap_provider_reads_unseen_with_mock_connection(tmp_path):
    secrets = SecretStore(MemorySecretBackend())
    account = apply_preset(
        Account(id="acc-g", email="user@gmail.com", provider="", imap_host=""),
        "gmail",
    )
    secrets.save_password(account.id, "gmail-app-password")
    fake = FakeImapConnection(account.imap_host, account.imap_port)

    provider = ImapMailProvider(account, secrets, imap_factory=lambda host, port: fake)
    provider.connect()
    messages = provider.list_unseen()
    provider.close()

    assert fake.logged_in is False
    assert fake.username == "user@gmail.com"
    assert fake.password == "gmail-app-password"
    assert fake.last_fetch[-1] == "(UID BODY.PEEK[])"
    assert len(messages) == 1
    assert messages[0].subject == "Your receipt"
    assert "payment" in messages[0].snippet.lower()


def test_imap_provider_loads_all_inbox_uids_not_only_last_forty(tmp_path):
    secrets = SecretStore(MemorySecretBackend())
    account = apply_preset(
        Account(id="acc-g", email="user@gmail.com", provider="", imap_host=""),
        "gmail",
    )
    secrets.save_password(account.id, "gmail-app-password")
    fake = FakeImapConnection(account.imap_host, account.imap_port)
    fake.unseen_uids = [str(uid).encode() for uid in range(1, 56)]

    provider = ImapMailProvider(account, secrets, imap_factory=lambda host, port: fake)
    provider.connect()
    uids = provider.list_inbox_uids()
    progress = []
    messages = provider.fetch_messages(uids, progress=lambda done, total: progress.append((done, total)))
    provider.close()

    assert len(uids) == 55
    assert len(messages) == 55
    assert uids[0] == "1"
    assert uids[-1] == "55"
    assert progress[0] == (0, 55)
    assert progress[-1] == (55, 55)


def test_html_newsletter_drops_style_blocks():
    html = (
        "<html><head><style>body { margin: 0 !important; }</style></head>"
        "<body><p>A look back at a year of API engineering.</p></body></html>"
    )
    text = html_to_text(html)
    assert "margin" not in text
    assert "API engineering" in text

    message = MimeMessage()
    message["Subject"] = "Issue"
    message.set_content(html, subtype="html")
    from mail_agent.providers.imap_client import extract_text

    extracted = extract_text(message)
    assert "API engineering" in extracted
    assert "margin" not in extracted
