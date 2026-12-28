"""Определение доступной памяти для выбора локальной модели."""

from __future__ import annotations

import shutil
import subprocess
from typing import Optional

from mail_agent.llm.model_select import HardwareProfile


def detect_hardware() -> HardwareProfile:
    return HardwareProfile(ram_gb=_detect_ram_gb(), vram_gb=_detect_vram_gb())


def _detect_ram_gb() -> float:
    try:
        import ctypes

        class MemoryStatus(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = MemoryStatus()
        status.dwLength = ctypes.sizeof(MemoryStatus)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return max(1.0, status.ullTotalPhys / (1024 ** 3))
    except Exception:
        pass
    return 8.0


def _detect_vram_gb() -> Optional[float]:
    nvidia = _nvidia_vram_gb()
    if nvidia:
        return nvidia
    return None


def _nvidia_vram_gb() -> Optional[float]:
    executable = shutil.which("nvidia-smi")
    if not executable:
        return None
    try:
        completed = subprocess.run(
            [
                executable,
                "--query-gpu=memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=8,
            check=False,
            creationflags=_no_window_flag(),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if completed.returncode != 0:
        return None
    values: list[float] = []
    for line in completed.stdout.splitlines():
        text = line.strip()
        if not text:
            continue
        try:
            values.append(float(text) / 1024.0)
        except ValueError:
            continue
    if not values:
        return None
    return max(values)


def _no_window_flag() -> int:
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)
