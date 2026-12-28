"""Автозапуск LM Studio, локального сервера и подходящей модели."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional, Protocol
from urllib.parse import urlparse

import httpx

from mail_agent.llm.hardware import detect_hardware
from mail_agent.llm.model_select import (
    HardwareProfile,
    LocalModel,
    ModelChoice,
    choose_mail_model,
    find_model_by_name,
    is_placeholder_model,
    model_from_lms_item,
)
from mail_agent.models import AppSettings

LM_STUDIO_PROCESS_NAMES = ("LM Studio.exe", "LM Studio")
DEFAULT_CONTEXT_LENGTH = 8192
START_ATTEMPTS = 5
RETRY_PAUSE_SECONDS = 2.0
ProgressCallback = Callable[[str], None]


class LmStudioRuntimeError(Exception):
    def __init__(self, message: str, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


@dataclass
class CommandResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""


@dataclass
class RuntimeResult:
    ok: bool
    message: str
    model_key: str = ""
    started_app: bool = False
    started_server: bool = False
    loaded_model: bool = False
    choice_reason: str = ""


class SupportsRuntime(Protocol):
    def ensure_ready(self, settings: AppSettings, progress: Optional[ProgressCallback] = None) -> RuntimeResult: ...


class CommandRunner(Protocol):
    def run(self, args: list[str], timeout: float = 60.0) -> CommandResult: ...
    def start(self, args: list[str], cwd: Optional[str] = None) -> None: ...
    def process_running(self, image_name: str) -> bool: ...


class SubprocessRunner:
    def run(self, args: list[str], timeout: float = 60.0) -> CommandResult:
        try:
            completed = subprocess.run(
                args,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
                creationflags=_no_window_flag(),
            )
        except subprocess.TimeoutExpired as exc:
            raise LmStudioRuntimeError(f"Команда не успела выполниться: {' '.join(args)}") from exc
        except OSError as exc:
            raise LmStudioRuntimeError(f"Не удалось выполнить {' '.join(args)}: {exc}") from exc
        return CommandResult(completed.returncode, completed.stdout or "", completed.stderr or "")

    def start(self, args: list[str], cwd: Optional[str] = None) -> None:
        try:
            subprocess.Popen(
                args,
                cwd=cwd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
            )
        except OSError as exc:
            raise LmStudioRuntimeError(f"Не удалось запустить {' '.join(args)}: {exc}") from exc

    def process_running(self, image_name: str) -> bool:
        try:
            completed = subprocess.run(
                ["tasklist", "/FI", f"IMAGENAME eq {image_name}", "/FO", "CSV", "/NH"],
                capture_output=True,
                text=True,
                timeout=8,
                check=False,
                creationflags=_no_window_flag(),
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        output = (completed.stdout or "").lower()
        return image_name.lower() in output and "no tasks" not in output and "нет задач" not in output


@dataclass
class LmStudioRuntime:
    runner: CommandRunner = field(default_factory=SubprocessRunner)
    hardware_detector: Callable[[], HardwareProfile] = detect_hardware
    sleeper: Callable[[float], None] = time.sleep
    clock: Callable[[], float] = time.monotonic
    http_get: Optional[Callable[[str], int]] = None
    lms_path: Optional[Path] = None
    app_path: Optional[Path] = None
    server_timeout: float = 60.0
    load_timeout: float = 180.0

    def ensure_ready(
        self,
        settings: AppSettings,
        progress: Optional[ProgressCallback] = None,
    ) -> RuntimeResult:
        report = progress or (lambda _text: None)
        if not settings.auto_start_lm_studio:
            return RuntimeResult(ok=True, message="Автозапуск LM Studio выключен")

        last_error: Optional[LmStudioRuntimeError] = None
        for attempt in range(1, START_ATTEMPTS + 1):
            if attempt > 1:
                report(f"Повтор {attempt} из {START_ATTEMPTS}: запускаю LM Studio и загружаю модель")
            try:
                return self._prepare_once(settings, report)
            except LmStudioRuntimeError as exc:
                if not _is_retryable_startup_error(exc):
                    raise
                last_error = exc
                report(f"Попытка {attempt} из {START_ATTEMPTS} не удалась: {exc}")
                if attempt == START_ATTEMPTS:
                    raise LmStudioRuntimeError(
                        f"{exc}. Сделано попыток: {START_ATTEMPTS}"
                    ) from exc
                self.sleeper(RETRY_PAUSE_SECONDS)
        raise last_error or LmStudioRuntimeError("Не удалось подготовить LM Studio")

    def _prepare_once(
        self,
        settings: AppSettings,
        report: ProgressCallback,
    ) -> RuntimeResult:
        lms = self._resolve_lms()
        started_app = False
        if not self._lm_studio_running():
            app = self._resolve_app()
            report("Запускаю LM Studio...")
            self.runner.start([str(app)], cwd=str(app.parent))
            started_app = True
            self._wait_until(self._daemon_running, timeout=45.0, label="LM Studio")
        else:
            report("LM Studio уже запущен")
            if not self._daemon_running():
                self.runner.run([str(lms), "daemon", "up"], timeout=45.0)
                self._wait_until(self._daemon_running, timeout=45.0, label="службы LM Studio")

        started_server = False
        if not self._server_ready(settings.lm_studio_url):
            report("Запускаю локальный сервер LM Studio...")
            port = _port_from_url(settings.lm_studio_url)
            result = self.runner.run(
                [str(lms), "server", "start", "--port", str(port)],
                timeout=45.0,
            )
            if result.returncode != 0 and not self._server_ready(settings.lm_studio_url):
                details = (result.stderr or result.stdout).strip()
                raise LmStudioRuntimeError(
                    "Не удалось запустить сервер LM Studio"
                    + (f": {details}" if details else ""),
                    retryable=True,
                )
            started_server = True
            self._wait_until(
                lambda: self._server_ready(settings.lm_studio_url),
                timeout=self.server_timeout,
                label="сервера LM Studio",
            )
        else:
            report("Локальный сервер LM Studio уже работает")

        models = self.list_llm_models()
        if not models:
            raise LmStudioRuntimeError("В LM Studio нет установленных языковых моделей")

        target, reason = self._select_model(models, settings)
        loaded = self.loaded_model_keys()
        loaded_now = False
        if target.model_key not in loaded and not _any_loaded_matches(loaded, target.model_key):
            report(f"Загружаю модель {target.display_name}...")
            self._load_model(target.model_key)
            loaded_now = True
        else:
            report(f"Модель {target.display_name} уже загружена")

        return RuntimeResult(
            ok=True,
            message=f"LM Studio готов, модель: {target.model_key}",
            model_key=target.model_key,
            started_app=started_app,
            started_server=started_server,
            loaded_model=loaded_now,
            choice_reason=reason,
        )

    def list_llm_models(self) -> list[LocalModel]:
        lms = self._resolve_lms()
        result = self.runner.run([str(lms), "ls", "--llm", "--json"], timeout=30.0)
        if result.returncode != 0:
            details = (result.stderr or result.stdout).strip()
            raise LmStudioRuntimeError(
                "Не удалось получить список моделей LM Studio"
                + (f": {details}" if details else ""),
                retryable=True,
            )
        payload = _parse_json_payload(result.stdout)
        if not isinstance(payload, list):
            raise LmStudioRuntimeError("LM Studio вернул неожиданный список моделей")
        models: list[LocalModel] = []
        for item in payload:
            if isinstance(item, dict):
                model = model_from_lms_item(item)
                if model and model.model_type == "llm":
                    models.append(model)
        return models

    def unload_model(self, model_key: str = "") -> RuntimeResult:
        try:
            lms = self._resolve_lms()
        except LmStudioRuntimeError as exc:
            return RuntimeResult(ok=False, message=str(exc), model_key=model_key)

        if not self._daemon_running() and not self._lm_studio_running():
            return RuntimeResult(ok=True, message="LM Studio не запущен, выгружать нечего", model_key=model_key)

        loaded = self._loaded_model_keys()
        if loaded == []:
            return RuntimeResult(ok=True, message="В памяти нет загруженной модели", model_key=model_key)

        target = (model_key or "").strip()
        if loaded and target and not is_placeholder_model(target) and not _any_loaded_matches(loaded, target):
            return RuntimeResult(
                ok=True,
                message=f"Модель {target} уже не загружена",
                model_key=target,
            )

        last_error = ""
        for attempt in range(1, 4):
            if target and not is_placeholder_model(target) and loaded:
                result = self.runner.run([str(lms), "unload", target], timeout=45.0)
                if result.returncode != 0:
                    result = self.runner.run([str(lms), "unload", "--all"], timeout=45.0)
            else:
                result = self.runner.run([str(lms), "unload", "--all"], timeout=45.0)
            if result.returncode != 0:
                last_error = (result.stderr or result.stdout).strip()
            remaining = self._loaded_model_keys()
            if remaining == []:
                return RuntimeResult(
                    ok=True,
                    message=f"Модель выгружена из памяти: {target or 'все локальные модели'}",
                    model_key=target,
                )
            if remaining is not None and target and not _any_loaded_matches(remaining, target):
                return RuntimeResult(
                    ok=True,
                    message=f"Модель выгружена из памяти: {target}",
                    model_key=target,
                )
            if remaining:
                loaded = remaining
            if attempt < 3:
                self.sleeper(1.0)

        remaining = self._loaded_model_keys() or loaded or []
        if remaining:
            return RuntimeResult(
                ok=False,
                message="Не удалось выгрузить модель из памяти"
                + (f": {last_error}" if last_error else f". Всё ещё загружена: {', '.join(remaining)}"),
                model_key=target,
            )
        return RuntimeResult(
            ok=True,
            message=f"Модель выгружена из памяти: {target or 'все локальные модели'}",
            model_key=target,
        )

    def loaded_model_keys(self) -> list[str]:
        return self._loaded_model_keys() or []

    def _loaded_model_keys(self) -> Optional[list[str]]:
        lms = self._resolve_lms()
        result = self.runner.run([str(lms), "ps", "--json"], timeout=20.0)
        if result.returncode != 0:
            return None
        payload = _parse_json_payload(result.stdout)
        keys: list[str] = []
        if isinstance(payload, list):
            for item in payload:
                if isinstance(item, dict):
                    key = str(
                        item.get("modelKey")
                        or item.get("identifier")
                        or item.get("path")
                        or ""
                    ).strip()
                    if key:
                        keys.append(key)
                elif isinstance(item, str) and item.strip():
                    keys.append(item.strip())
        return keys

    def _select_model(
        self,
        models: list[LocalModel],
        settings: AppSettings,
    ) -> tuple[LocalModel, str]:
        if not settings.auto_select_lm_model and not is_placeholder_model(settings.lm_studio_model):
            chosen = find_model_by_name(models, settings.lm_studio_model)
            if not chosen:
                raise LmStudioRuntimeError(
                    f"Модель «{settings.lm_studio_model}» не найдена среди установленных"
                )
            return chosen, "выбрана модель из настроек"

        hardware = self.hardware_detector()
        choice: Optional[ModelChoice] = choose_mail_model(models, hardware)
        if not choice:
            raise LmStudioRuntimeError(
                "Не нашлось установленной модели, которая подходит для сортировки почты"
            )
        return choice.model, choice.reason

    def _load_model(self, model_key: str) -> None:
        lms = self._resolve_lms()
        args = [
            str(lms),
            "load",
            model_key,
            "--yes",
            "--context-length",
            str(DEFAULT_CONTEXT_LENGTH),
        ]
        result = self.runner.run(args, timeout=self.load_timeout)
        if result.returncode != 0:
            retry = self.runner.run(
                [str(lms), "unload", "--all"],
                timeout=45.0,
            )
            if retry.returncode == 0:
                result = self.runner.run(args, timeout=self.load_timeout)
        if result.returncode != 0:
            details = (result.stderr or result.stdout).strip()
            raise LmStudioRuntimeError(
                f"Не удалось загрузить модель {model_key}"
                + (f": {details}" if details else ""),
                retryable=True,
            )
        self._wait_until(
            lambda: model_key in self.loaded_model_keys()
            or _any_loaded_matches(self.loaded_model_keys(), model_key),
            timeout=30.0,
            label=f"загрузки модели {model_key}",
        )

    def _resolve_lms(self) -> Path:
        if self.lms_path and self.lms_path.exists():
            return self.lms_path
        found = find_lms_executable()
        if not found:
            raise LmStudioRuntimeError(
                "Не найден lms.exe. Установите LM Studio и CLI из каталога пользователя."
            )
        self.lms_path = found
        return found

    def _resolve_app(self) -> Path:
        if self.app_path and self.app_path.exists():
            return self.app_path
        found = find_lm_studio_executable()
        if not found:
            raise LmStudioRuntimeError(
                "Не найден LM Studio.exe. Укажите установку LM Studio и повторите запуск."
            )
        self.app_path = found
        return found

    def _lm_studio_running(self) -> bool:
        return any(self.runner.process_running(name) for name in ("LM Studio.exe",))

    def _daemon_running(self) -> bool:
        try:
            lms = self._resolve_lms()
            result = self.runner.run([str(lms), "daemon", "status"], timeout=12.0)
        except LmStudioRuntimeError:
            return False
        text = f"{result.stdout} {result.stderr}".lower()
        return result.returncode == 0 and "running" in text

    def _server_ready(self, base_url: str) -> bool:
        url = base_url.rstrip("/") + "/models"
        getter = self.http_get or _http_status
        try:
            return getter(url) < 400
        except Exception:
            return False

    def _wait_until(self, predicate: Callable[[], bool], timeout: float, label: str) -> None:
        deadline = self.clock() + timeout
        while self.clock() < deadline:
            if predicate():
                return
            self.sleeper(0.5)
        raise LmStudioRuntimeError(f"Не дождался запуска {label}", retryable=True)


def find_lms_executable() -> Optional[Path]:
    candidates = [
        Path(os.environ.get("LM_STUDIO_LMS", "")),
        Path.home() / ".lmstudio" / "bin" / "lms.exe",
        Path.home() / ".lmstudio" / "bin" / "lms",
    ]
    which = shutil.which("lms")
    if which:
        candidates.insert(0, Path(which))
    for path in candidates:
        if path and path.exists():
            return path
    return None


def find_lm_studio_executable() -> Optional[Path]:
    env_path = os.environ.get("LM_STUDIO_APP")
    candidates: list[Path] = []
    if env_path:
        candidates.append(Path(env_path))
    install_info = Path.home() / ".lmstudio" / ".internal" / "app-install-location.json"
    if install_info.exists():
        try:
            payload = json.loads(install_info.read_text(encoding="utf-8"))
            raw = payload.get("path")
            if raw:
                candidates.append(Path(raw))
        except (OSError, json.JSONDecodeError):
            pass
    local_app = os.environ.get("LOCALAPPDATA")
    program_files = os.environ.get("PROGRAMFILES")
    extra = [
        Path(r"D:\LLM\LM Studio\LM Studio.exe"),
        Path.home() / "AppData" / "Local" / "Programs" / "LM Studio" / "LM Studio.exe",
    ]
    if local_app:
        extra.append(Path(local_app) / "Programs" / "LM Studio" / "LM Studio.exe")
        extra.append(Path(local_app) / "LM Studio" / "LM Studio.exe")
    if program_files:
        extra.append(Path(program_files) / "LM Studio" / "LM Studio.exe")
    candidates.extend(extra)
    for path in candidates:
        if path.exists():
            return path
    return None


def _http_status(url: str) -> int:
    with httpx.Client(timeout=2.0, trust_env=False) as client:
        response = client.get(url)
        return response.status_code


def _port_from_url(base_url: str) -> int:
    parsed = urlparse(base_url)
    if parsed.port:
        return parsed.port
    return 1234


def _parse_json_payload(text: str):
    raw = (text or "").strip()
    if not raw:
        return []
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        start_list = raw.find("[")
        start_obj = raw.find("{")
        starts = [index for index in (start_list, start_obj) if index >= 0]
        if not starts:
            raise LmStudioRuntimeError("LM Studio вернул ответ без JSON")
        start = min(starts)
        return json.loads(raw[start:])


def _is_retryable_startup_error(exc: LmStudioRuntimeError) -> bool:
    if exc.retryable:
        return True
    text = str(exc)
    return text.startswith("Не удалось загрузить модель") or text.startswith("Не дождался запуска")


def _any_loaded_matches(loaded: list[str], model_key: str) -> bool:
    needle = model_key.lower()
    return any(needle in item.lower() or item.lower() in needle for item in loaded)


def _no_window_flag() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)
