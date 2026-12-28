from mail_agent.llm.lmstudio_runtime import (
    CommandResult,
    LmStudioRuntime,
    LmStudioRuntimeError,
)
from mail_agent.llm.model_select import (
    HardwareProfile,
    choose_mail_model,
    model_from_lms_item,
    parse_params_billions,
)
from mail_agent.models import AppSettings
from mail_agent.storage import Storage


GEMMA_E4B = {
    "type": "llm",
    "modelKey": "google/gemma-4-e4b",
    "displayName": "Gemma 4 E4B",
    "publisher": "google",
    "sizeBytes": 6326918619,
    "paramsString": "7.5B",
    "architecture": "gemma4",
    "quantization": {"name": "Q4_K_M", "bits": 4},
    "trainedForToolUse": True,
    "vision": True,
}
GEMMA_26B = {
    "type": "llm",
    "modelKey": "google/gemma-4-26b-a4b-qat",
    "displayName": "Gemma 4 26B A4B QAT",
    "publisher": "google",
    "sizeBytes": 15634264392,
    "paramsString": "26B-A4B",
    "architecture": "gemma4",
    "quantization": {"name": "Q4_0", "bits": 4},
    "trainedForToolUse": True,
    "vision": True,
}
QWEN_9B = {
    "type": "llm",
    "modelKey": "qwen/qwen3.5-9b",
    "displayName": "Qwen3.5 9B",
    "publisher": "qwen",
    "sizeBytes": 6548927711,
    "paramsString": "9B",
    "architecture": "qwen35",
    "quantization": {"name": "Q4_K_M", "bits": 4},
    "trainedForToolUse": True,
    "vision": True,
}
EMBEDDING = {
    "type": "embedding",
    "modelKey": "text-embedding-nomic-embed-text-v1.5",
    "displayName": "Nomic Embed Text v1.5",
    "sizeBytes": 84106624,
}


def _models(*items):
    return [model_from_lms_item(item) for item in items]


def test_parse_dense_and_moe_params():
    assert parse_params_billions("7.5B") == (7.5, 7.5)
    assert parse_params_billions("26B-A4B") == (26.0, 4.0)
    assert parse_params_billions("9B") == (9.0, 9.0)


def test_embedding_models_are_ignored():
    models = _models(EMBEDDING, QWEN_9B)
    choice = choose_mail_model(models, HardwareProfile(ram_gb=32, vram_gb=16))
    assert choice is not None
    assert choice.model.model_key == "qwen/qwen3.5-9b"


def test_selects_qwen_on_16gb_gpu_instead_of_tight_26b():
    models = _models(GEMMA_E4B, GEMMA_26B, QWEN_9B, EMBEDDING)
    choice = choose_mail_model(models, HardwareProfile(ram_gb=32, vram_gb=16))
    assert choice is not None
    assert choice.model.model_key == "qwen/qwen3.5-9b"


def test_selects_larger_model_when_vram_has_headroom():
    models = _models(GEMMA_E4B, GEMMA_26B, QWEN_9B)
    choice = choose_mail_model(models, HardwareProfile(ram_gb=64, vram_gb=24))
    assert choice is not None
    assert choice.model.model_key == "google/gemma-4-26b-a4b-qat"


def test_settings_roundtrip_keeps_lm_studio_autostart_flags(tmp_path):
    storage = Storage(tmp_path / "settings.sqlite3")
    settings = AppSettings(
        lm_studio_model="qwen/qwen3.5-9b",
        auto_start_lm_studio=False,
        auto_select_lm_model=False,
        quit_on_window_close=True,
        mail_load_limit=80,
    )
    storage.save_settings(settings)
    loaded = storage.load_settings()
    assert loaded.lm_studio_model == "qwen/qwen3.5-9b"
    assert loaded.auto_start_lm_studio is False
    assert loaded.auto_select_lm_model is False
    assert loaded.quit_on_window_close is True
    assert loaded.mail_load_limit == 80
    assert AppSettings().mail_load_limit == 250
    settings.category_receipt = "только кассовые чеки"
    storage.save_settings(settings)
    assert storage.load_settings().category_receipt == "только кассовые чеки"


class FakeRunner:
    def __init__(self) -> None:
        self.commands: list[list[str]] = []
        self.started: list[list[str]] = []
        self.running = False
        self.server_on = False
        self.loaded: list[str] = []
        self.models = [GEMMA_E4B, GEMMA_26B, QWEN_9B, EMBEDDING]
        self.load_failures_left = 0
        self.ps_failures_left = 0

    def run(self, args: list[str], timeout: float = 60.0) -> CommandResult:
        self.commands.append(args)
        joined = " ".join(args)
        if "daemon" in args and "status" in args:
            if self.running:
                return CommandResult(0, "LM Studio is running")
            return CommandResult(1, "not running")
        if "daemon" in args and "up" in args:
            self.running = True
            return CommandResult(0, "started")
        if "server" in args and "start" in args:
            self.server_on = True
            return CommandResult(0, "server started")
        if "ls" in args:
            import json

            return CommandResult(0, json.dumps(self.models))
        if "ps" in args:
            import json

            if self.ps_failures_left:
                self.ps_failures_left -= 1
                return CommandResult(1, "", "busy")
            payload = [{"modelKey": key} for key in self.loaded]
            return CommandResult(0, json.dumps(payload))
        if "load" in args:
            if self.load_failures_left:
                self.load_failures_left -= 1
                return CommandResult(1, "", "model not ready")
            self.loaded = [args[2]]
            return CommandResult(0, f"loaded {args[2]}")
        if "unload" in args:
            if "--all" in args or "-a" in args or len(args) < 3:
                self.loaded = []
            else:
                target = args[2]
                self.loaded = [
                    key for key in self.loaded if target not in key and key not in target
                ]
            return CommandResult(0, "unloaded")
        return CommandResult(1, "", f"unexpected: {joined}")

    def start(self, args: list[str], cwd=None) -> None:
        self.started.append(args)
        self.running = True

    def process_running(self, image_name: str) -> bool:
        return self.running


def test_runtime_starts_app_server_and_loads_optimal_model(tmp_path):
    runner = FakeRunner()
    runtime = LmStudioRuntime(
        runner=runner,
        hardware_detector=lambda: HardwareProfile(ram_gb=32, vram_gb=16),
        sleeper=lambda _seconds: None,
        http_get=lambda _url: 200 if runner.server_on else (_ for _ in ()).throw(ConnectionError()),
        lms_path=tmp_path / "lms.exe",
        app_path=tmp_path / "LM Studio.exe",
    )
    (tmp_path / "lms.exe").write_text("", encoding="utf-8")
    (tmp_path / "LM Studio.exe").write_text("", encoding="utf-8")

    result = runtime.ensure_ready(AppSettings())
    assert result.ok is True
    assert result.started_app is True
    assert result.started_server is True
    assert result.loaded_model is True
    assert result.model_key == "qwen/qwen3.5-9b"
    assert runner.started
    assert any("server" in command and "start" in command for command in runner.commands)
    assert any(command[1] == "load" and command[2] == "qwen/qwen3.5-9b" for command in runner.commands)


def test_runtime_skips_start_when_already_ready(tmp_path):
    runner = FakeRunner()
    runner.running = True
    runner.server_on = True
    runner.loaded = ["qwen/qwen3.5-9b"]
    runtime = LmStudioRuntime(
        runner=runner,
        hardware_detector=lambda: HardwareProfile(ram_gb=32, vram_gb=16),
        sleeper=lambda _seconds: None,
        http_get=lambda _url: 200,
        lms_path=tmp_path / "lms.exe",
        app_path=tmp_path / "LM Studio.exe",
    )
    (tmp_path / "lms.exe").write_text("", encoding="utf-8")
    (tmp_path / "LM Studio.exe").write_text("", encoding="utf-8")

    result = runtime.ensure_ready(AppSettings())
    assert result.ok is True
    assert result.started_app is False
    assert result.started_server is False
    assert result.loaded_model is False
    assert runner.started == []
    assert not any(len(command) > 1 and command[1] == "load" for command in runner.commands)


def test_runtime_disabled_does_nothing(tmp_path):
    runner = FakeRunner()
    runtime = LmStudioRuntime(runner=runner, lms_path=tmp_path / "lms.exe")
    result = runtime.ensure_ready(AppSettings(auto_start_lm_studio=False))
    assert result.ok is True
    assert runner.commands == []
    assert runner.started == []


def test_runtime_uses_manual_model_when_autoselect_disabled(tmp_path):
    runner = FakeRunner()
    runner.running = True
    runner.server_on = True
    runtime = LmStudioRuntime(
        runner=runner,
        hardware_detector=lambda: HardwareProfile(ram_gb=32, vram_gb=16),
        sleeper=lambda _seconds: None,
        http_get=lambda _url: 200,
        lms_path=tmp_path / "lms.exe",
        app_path=tmp_path / "LM Studio.exe",
    )
    (tmp_path / "lms.exe").write_text("", encoding="utf-8")
    result = runtime.ensure_ready(
        AppSettings(auto_select_lm_model=False, lm_studio_model="google/gemma-4-e4b")
    )
    assert result.model_key == "google/gemma-4-e4b"


def test_runtime_unloads_agent_model(tmp_path):
    runner = FakeRunner()
    runner.running = True
    runner.server_on = True
    runner.loaded = ["qwen/qwen3.5-9b", "google/gemma-4-e4b"]
    runtime = LmStudioRuntime(
        runner=runner,
        lms_path=tmp_path / "lms.exe",
        app_path=tmp_path / "LM Studio.exe",
    )
    (tmp_path / "lms.exe").write_text("", encoding="utf-8")

    result = runtime.unload_model("qwen/qwen3.5-9b")
    assert result.ok is True
    assert runner.loaded == ["google/gemma-4-e4b"]
    assert any(command[1] == "unload" and command[2] == "qwen/qwen3.5-9b" for command in runner.commands)


def test_runtime_unload_retries_when_model_list_is_busy(tmp_path):
    runner = FakeRunner()
    runner.running = True
    runner.loaded = ["qwen/qwen3.5-9b"]
    runner.ps_failures_left = 1
    runtime = LmStudioRuntime(
        runner=runner,
        sleeper=lambda _seconds: None,
        lms_path=tmp_path / "lms.exe",
    )
    (tmp_path / "lms.exe").write_text("", encoding="utf-8")

    result = runtime.unload_model("qwen/qwen3.5-9b")
    assert result.ok is True
    assert runner.loaded == []
    assert any(len(command) > 1 and command[1] == "unload" for command in runner.commands)


def test_runtime_unload_is_noop_when_nothing_loaded(tmp_path):
    runner = FakeRunner()
    runner.running = True
    runtime = LmStudioRuntime(
        runner=runner,
        lms_path=tmp_path / "lms.exe",
    )
    (tmp_path / "lms.exe").write_text("", encoding="utf-8")

    result = runtime.unload_model("qwen/qwen3.5-9b")
    assert result.ok is True
    assert not any(len(command) > 1 and command[1] == "unload" for command in runner.commands)


def test_runtime_retries_model_load_until_lm_studio_is_ready(tmp_path):
    runner = FakeRunner()
    runner.load_failures_left = 2
    progress = []
    runtime = LmStudioRuntime(
        runner=runner,
        hardware_detector=lambda: HardwareProfile(ram_gb=32, vram_gb=16),
        sleeper=lambda _seconds: None,
        http_get=lambda _url: 200 if runner.server_on else (_ for _ in ()).throw(ConnectionError()),
        lms_path=tmp_path / "lms.exe",
        app_path=tmp_path / "LM Studio.exe",
    )
    (tmp_path / "lms.exe").write_text("", encoding="utf-8")
    (tmp_path / "LM Studio.exe").write_text("", encoding="utf-8")

    result = runtime.ensure_ready(AppSettings(), progress=progress.append)

    assert result.ok is True
    assert result.model_key == "qwen/qwen3.5-9b"
    assert sum(1 for command in runner.commands if len(command) > 1 and command[1] == "load") == 3
    assert any("Попытка 1 из 5" in text for text in progress)
    assert any("Повтор 2 из 5" in text for text in progress)


def test_runtime_stops_after_five_failed_model_loads(tmp_path):
    runner = FakeRunner()
    runner.load_failures_left = 20
    runtime = LmStudioRuntime(
        runner=runner,
        hardware_detector=lambda: HardwareProfile(ram_gb=32, vram_gb=16),
        sleeper=lambda _seconds: None,
        http_get=lambda _url: 200 if runner.server_on else (_ for _ in ()).throw(ConnectionError()),
        lms_path=tmp_path / "lms.exe",
        app_path=tmp_path / "LM Studio.exe",
    )
    (tmp_path / "lms.exe").write_text("", encoding="utf-8")
    (tmp_path / "LM Studio.exe").write_text("", encoding="utf-8")

    try:
        runtime.ensure_ready(AppSettings())
        raised = None
    except LmStudioRuntimeError as exc:
        raised = exc
    assert raised is not None
    assert "Сделано попыток: 5" in str(raised)
    assert sum(1 for command in runner.commands if len(command) > 1 and command[1] == "load") == 10


def test_runtime_errors_when_no_llm_models(tmp_path):
    runner = FakeRunner()
    runner.running = True
    runner.server_on = True
    runner.models = [EMBEDDING]
    runtime = LmStudioRuntime(
        runner=runner,
        sleeper=lambda _seconds: None,
        http_get=lambda _url: 200,
        lms_path=tmp_path / "lms.exe",
        app_path=tmp_path / "LM Studio.exe",
    )
    (tmp_path / "lms.exe").write_text("", encoding="utf-8")
    try:
        runtime.ensure_ready(AppSettings())
        raised = False
    except LmStudioRuntimeError:
        raised = True
    assert raised is True
