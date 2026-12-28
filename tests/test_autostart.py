from mail_agent.autostart import AutostartManager, MemoryRegistryBackend, RUN_KEY, WinRegBackend


class FakeWinregKey:
    def __init__(self, store):
        self.store = store

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class FakeWinreg:
    HKEY_CURRENT_USER = object()
    KEY_SET_VALUE = 1
    KEY_READ = 2
    REG_SZ = 1

    def __init__(self):
        self.values = {}

    def OpenKey(self, root, path, reserved, access):
        assert path == RUN_KEY
        return FakeWinregKey(self.values)

    def SetValueEx(self, key, name, reserved, typ, value):
        self.values[name] = value

    def QueryValueEx(self, key, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        return self.values[name], self.REG_SZ

    def DeleteValue(self, key, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        del self.values[name]


def test_memory_autostart_register_and_unregister():
    manager = AutostartManager(MemoryRegistryBackend(), value_name="LocalAIMailAgentTest")
    assert manager.is_enabled() is False
    command = manager.enable('"pythonw.exe" -m mail_agent')
    assert manager.is_enabled() is True
    assert "mail_agent" in command
    manager.disable()
    assert manager.is_enabled() is False


def test_winreg_backend_register_and_unregister(monkeypatch):
    fake = FakeWinreg()
    monkeypatch.setattr("winreg.OpenKey", fake.OpenKey)
    monkeypatch.setattr("winreg.SetValueEx", fake.SetValueEx)
    monkeypatch.setattr("winreg.QueryValueEx", fake.QueryValueEx)
    monkeypatch.setattr("winreg.DeleteValue", fake.DeleteValue)
    monkeypatch.setattr("winreg.HKEY_CURRENT_USER", fake.HKEY_CURRENT_USER)
    monkeypatch.setattr("winreg.KEY_SET_VALUE", fake.KEY_SET_VALUE)
    monkeypatch.setattr("winreg.KEY_READ", fake.KEY_READ)
    monkeypatch.setattr("winreg.REG_SZ", fake.REG_SZ)

    backend = WinRegBackend()
    manager = AutostartManager(backend, value_name="LocalAIMailAgentTest")
    manager.enable("agent-command")
    assert manager.is_enabled() is True
    assert fake.values["LocalAIMailAgentTest"] == "agent-command"
    manager.disable()
    assert manager.is_enabled() is False
    assert "LocalAIMailAgentTest" not in fake.values
