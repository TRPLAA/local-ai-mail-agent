from mail_agent import APP_NAME, __version__
from mail_agent.paths import db_path, user_data_dir


def test_package_metadata():
    assert APP_NAME == "Local AI Mail Agent"
    assert __version__


def test_user_data_dir_is_outside_repo(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_AGENT_DATA_DIR", str(tmp_path / "agent-data"))
    data_dir = user_data_dir()
    assert data_dir.exists()
    assert data_dir == tmp_path / "agent-data"
    assert db_path().parent == data_dir
