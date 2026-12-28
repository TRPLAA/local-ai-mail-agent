import os

from mail_agent.gui.app import smoke_start


def test_gui_smoke_starts_offscreen(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_AGENT_DATA_DIR", str(tmp_path / "gui-data"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    assert smoke_start() == 0
