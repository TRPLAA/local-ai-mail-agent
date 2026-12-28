"""Выбор локальной модели LM Studio для сортировки почты."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Optional


FAMILY_BONUS = {
    "qwen": 10.0,
    "gemma": 8.0,
    "llama": 7.0,
    "mistral": 6.0,
    "phi": 5.0,
}

PLACEHOLDER_MODELS = {"", "local-model", "auto"}


@dataclass(frozen=True)
class LocalModel:
    model_key: str
    display_name: str
    model_type: str
    size_bytes: int
    params_string: str = ""
    architecture: str = ""
    publisher: str = ""
    quantization_bits: Optional[int] = None
    trained_for_tool_use: bool = False
    vision: bool = False

    @property
    def size_gb(self) -> float:
        return self.size_bytes / (1024 ** 3)


@dataclass(frozen=True)
class HardwareProfile:
    ram_gb: float
    vram_gb: Optional[float] = None


@dataclass(frozen=True)
class ModelChoice:
    model: LocalModel
    score: float
    reason: str


def parse_params_billions(params_string: str) -> tuple[float, float]:
    text = (params_string or "").strip().upper().replace(" ", "")
    if not text:
        return 0.0, 0.0
    moe = re.fullmatch(r"(\d+(?:\.\d+)?)B-A(\d+(?:\.\d+)?)B", text)
    if moe:
        total = float(moe.group(1))
        active = float(moe.group(2))
        return total, active
    dense = re.fullmatch(r"(\d+(?:\.\d+)?)B", text)
    if dense:
        value = float(dense.group(1))
        return value, value
    match = re.search(r"(\d+(?:\.\d+)?)", text)
    if match:
        value = float(match.group(1))
        return value, value
    return 0.0, 0.0


def is_placeholder_model(model_name: str) -> bool:
    return (model_name or "").strip().lower() in PLACEHOLDER_MODELS


def model_from_lms_item(item: dict) -> Optional[LocalModel]:
    model_key = str(item.get("modelKey") or item.get("path") or "").strip()
    if not model_key:
        return None
    quantization = item.get("quantization") or {}
    bits = quantization.get("bits")
    try:
        bits_value = int(bits) if bits is not None else None
    except (TypeError, ValueError):
        bits_value = None
    try:
        size_bytes = int(item.get("sizeBytes") or 0)
    except (TypeError, ValueError):
        size_bytes = 0
    return LocalModel(
        model_key=model_key,
        display_name=str(item.get("displayName") or model_key),
        model_type=str(item.get("type") or "llm").lower(),
        size_bytes=size_bytes,
        params_string=str(item.get("paramsString") or ""),
        architecture=str(item.get("architecture") or ""),
        publisher=str(item.get("publisher") or ""),
        quantization_bits=bits_value,
        trained_for_tool_use=bool(item.get("trainedForToolUse")),
        vision=bool(item.get("vision")),
    )


def score_model(model: LocalModel, hardware: HardwareProfile) -> Optional[ModelChoice]:
    if model.model_type != "llm":
        return None
    if model.size_bytes <= 0:
        return None

    size_gb = model.size_gb
    total_b, active_b = parse_params_billions(model.params_string)
    vram = hardware.vram_gb
    ram = hardware.ram_gb
    fits_gpu = bool(vram) and (size_gb + 1.2) <= vram
    fits_ram = (size_gb + 4.0) <= ram
    if not fits_gpu and not fits_ram:
        return None

    score = 0.0
    reasons: list[str] = []

    score += min(total_b, 40.0) * 1.5
    score += min(active_b, 14.0)
    if model.trained_for_tool_use:
        score += 6.0
        reasons.append("умеет следовать инструкциям")

    family = _family_name(model)
    bonus = FAMILY_BONUS.get(family, 0.0)
    if bonus:
        score += bonus
        reasons.append(f"семейство {family}")

    bits = model.quantization_bits
    if bits is None or bits >= 4:
        score += 3.0
    else:
        score -= 8.0
        reasons.append("слишком сильное сжатие")

    if 6.0 <= active_b <= 14.0:
        score += 12.0
        reasons.append("размер подходит для классификации писем")
    elif 0 < active_b < 3.0:
        score -= 15.0
        reasons.append("модель слишком маленькая")

    if fits_gpu:
        score += 25.0
        headroom = (vram or 0.0) - size_gb
        if headroom < 1.5:
            score -= 18.0
            reasons.append("почти заполняет видеопамять")
        elif headroom >= 3.0:
            score += 6.0
            reasons.append("целиком помещается в GPU с запасом")
        else:
            reasons.append("помещается в GPU")
    else:
        score -= 20.0
        reasons.append("не помещается в GPU, будет медленнее")

    reason = (
        f"{model.display_name}: {', '.join(reasons)}"
        if reasons
        else model.display_name
    )
    return ModelChoice(model=model, score=score, reason=reason)


def choose_mail_model(
    models: Iterable[LocalModel],
    hardware: HardwareProfile,
) -> Optional[ModelChoice]:
    ranked: list[ModelChoice] = []
    for model in models:
        choice = score_model(model, hardware)
        if choice is not None:
            ranked.append(choice)
    if not ranked:
        return None
    ranked.sort(key=lambda item: (item.score, item.model.size_bytes), reverse=True)
    return ranked[0]


def find_model_by_name(models: Iterable[LocalModel], name: str) -> Optional[LocalModel]:
    needle = (name or "").strip().lower()
    if not needle:
        return None
    llm_models = [model for model in models if model.model_type == "llm"]
    for model in llm_models:
        if model.model_key.lower() == needle or model.display_name.lower() == needle:
            return model
    for model in llm_models:
        if needle in model.model_key.lower() or needle in model.display_name.lower():
            return model
    return None


def _family_name(model: LocalModel) -> str:
    haystack = " ".join(
        [model.model_key, model.display_name, model.architecture, model.publisher]
    ).lower()
    for family in FAMILY_BONUS:
        if family in haystack:
            return family
    return ""
