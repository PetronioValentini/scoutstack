"""Hugging Face Hub public API discovery and model/space auditor."""

from __future__ import annotations

import re
from typing import Any

import httpx

from scoutstack.core.cache import LocalCache
from scoutstack.core.config import USER_AGENT, Settings
from scoutstack.core.http import get_with_retry
from scoutstack.core.models import (
    CompatibilityCheck,
    ProjectProfile,
    ToolCandidateAudit,
)
from scoutstack.core.scoring import evaluate_compatibility

_HF_API = "https://huggingface.co/api"
_PARAM_SCALE_RE = re.compile(r"(?:^|[^a-z0-9])(\d+(?:\.\d+)?)\s*b(?:$|[^a-z0-9])", re.I)


def _hf_headers(settings: Settings) -> dict[str, str]:
    headers = {"User-Agent": USER_AGENT}
    if settings.hf_token:
        headers["Authorization"] = f"Bearer {settings.hf_token}"
    return headers


def normalize_hf_id(raw: str) -> str | None:
    """Normalize a Hugging Face URL or org/model identifier."""
    cleaned = raw.strip().rstrip("/")
    match = re.search(
        r"(?:huggingface\.co|hf\.co)/((?:spaces/|datasets/)?[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)",
        cleaned,
        re.I,
    )
    if match:
        candidate = match.group(1)
    elif re.match(r"^(?:spaces/|datasets/)?[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", cleaned):
        candidate = cleaned
    else:
        return None

    segments = candidate.split("/")
    if any(seg in {"", ".", ".."} for seg in segments):
        return None
    return candidate


def _extract_license_from_tags(tags: list[str], card_data: dict[str, Any]) -> str | None:
    if isinstance(card_data.get("license"), str) and card_data["license"].strip():
        return str(card_data["license"]).strip()
    for tag in tags:
        if tag.startswith("license:"):
            return tag.split(":", 1)[1].strip()
    return None


def _extract_param_billions(data: dict[str, Any], tags: list[str], model_id: str) -> float | None:
    safetensors = data.get("safetensors")
    if isinstance(safetensors, dict):
        total = safetensors.get("total")
        if isinstance(total, (int, float)) and total > 0:
            return round(float(total) / 1e9, 2)
        params_map = safetensors.get("parameters")
        if isinstance(params_map, dict) and params_map:
            summed = sum(v for v in params_map.values() if isinstance(v, (int, float)))
            if summed > 0:
                return round(float(summed) / 1e9, 2)

    for candidate in (model_id, *tags):
        match = _PARAM_SCALE_RE.search(candidate)
        if match:
            val = float(match.group(1))
            if 0.05 <= val <= 1000.0:
                return val
    return None


def _infer_hardware_notes(
    data: dict[str, Any],
    tags: list[str],
    model_id: str,
) -> tuple[list[str], float | None, float | None]:
    notes: list[str] = []
    joined = " ".join(tags).lower() + " " + model_id.lower()
    is_fp8 = any(tok in joined for tok in ("fp8", "float8"))
    is_4bit = any(
        tok in joined for tok in ("gguf", "mlx", "awq", "gptq", "exl2", "int4", "4bit", "q4_")
    )
    is_quantized = is_4bit or is_fp8

    estimated_vram_gb: float | None = None
    quantized_vram_gb: float | None = None

    params_b = _extract_param_billions(data, tags, model_id)
    if params_b is not None:
        fp16_vram = max(1.0, round(params_b * 2.2, 1))
        fp8_vram = max(0.8, round(params_b * 1.2, 1))
        q4_vram = max(0.5, round(params_b * 0.75, 1))
        if is_4bit:
            estimated_vram_gb = q4_vram
            quantized_vram_gb = q4_vram
            notes.append(
                f"Quantized model (~{params_b:g}B params): estimated ~{q4_vram:g} GB VRAM (quantized) / ~{fp16_vram:g} GB VRAM (FP16)."
            )
        elif is_fp8:
            estimated_vram_gb = fp8_vram
            quantized_vram_gb = q4_vram
            notes.append(
                f"FP8 model (~{params_b:g}B params): estimated ~{fp8_vram:g} GB VRAM (FP8) or ~{q4_vram:g} GB VRAM if 4-bit quantized."
            )
        else:
            estimated_vram_gb = fp16_vram
            quantized_vram_gb = q4_vram
            notes.append(
                f"Model weights (~{params_b:g}B params): estimated ~{fp16_vram:g} GB VRAM (FP16) or ~{q4_vram:g} GB VRAM if 4-bit quantized."
            )
    elif any(
        tok in joined
        for tok in ("diffusers", "safetensors", "transformers", "3d", "image-to-3d", "text-to-3d")
    ):
        notes.append(
            "AI model weights (parameter count unreported; verify VRAM & quantization requirements)."
        )

    if is_quantized:
        notes.append("Quantized/local-friendly format detected (GGUF/MLX/INT4/FP8).")
    return notes, estimated_vram_gb, quantized_vram_gb


async def search_hf_models(
    query: str,
    *,
    settings: Settings,
    cache: LocalCache,
    client: httpx.AsyncClient,
    limit: int = 6,
) -> list[str]:
    """Search Hugging Face Hub for trending/popular models matching a topic."""
    clamped = max(1, min(15, limit))
    cache_key = f"{query.strip().lower()}|n={clamped}"
    cached = cache.get_json("hf_search", cache_key)
    if isinstance(cached, list):
        return [str(item) for item in cached]

    resp = await get_with_retry(
        client,
        f"{_HF_API}/models",
        params={"search": query.strip(), "sort": "likes", "direction": "-1", "limit": clamped},
        headers=_hf_headers(settings),
    )
    resp.raise_for_status()
    items = resp.json()
    model_ids = [str(item["id"]) for item in items if isinstance(item, dict) and item.get("id")]
    if model_ids:
        cache.set_json(
            "hf_search", cache_key, model_ids, ttl_seconds=settings.search_cache_ttl_seconds
        )
    return model_ids


async def audit_hf_model(
    model_id_or_url: str,
    *,
    settings: Settings,
    cache: LocalCache,
    client: httpx.AsyncClient,
    profile: ProjectProfile | None = None,
    mentioned_in_videos: list[str] | None = None,
) -> ToolCandidateAudit | None:
    """Audit a Hugging Face model or Space for license, adoption, recency, and compatibility."""
    canonical = normalize_hf_id(model_id_or_url)
    if not canonical:
        return None

    is_space = canonical.startswith("spaces/")
    is_dataset = canonical.startswith("datasets/")
    if is_space:
        endpoint = f"{_HF_API}/spaces/{canonical.removeprefix('spaces/')}"
        web_url = f"https://huggingface.co/{canonical}"
    elif is_dataset:
        endpoint = f"{_HF_API}/datasets/{canonical.removeprefix('datasets/')}"
        web_url = f"https://huggingface.co/{canonical}"
    else:
        endpoint = f"{_HF_API}/models/{canonical}"
        web_url = f"https://huggingface.co/{canonical}"

    raw_data: dict[str, Any] | None = cache.get_json("hf_audit", canonical.lower())
    if raw_data is None:
        resp = await get_with_retry(client, endpoint, headers=_hf_headers(settings))
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        data = resp.json()
        tags = [str(t) for t in data.get("tags") or []]
        card = data.get("cardData") if isinstance(data.get("cardData"), dict) else {}

        license_spdx = _extract_license_from_tags(tags, card)
        pipeline = data.get("pipeline_tag")
        kind_label = "Space" if is_space else "Dataset" if is_dataset else "Model"
        description = f"Hugging Face {kind_label}"
        if pipeline:
            description += f" ({pipeline})"

        hw_notes, est_vram, q4_vram = _infer_hardware_notes(data, tags, canonical)
        lower_tags = {t.lower() for t in tags}
        is_python_ecosystem = not is_dataset and not (
            ("gguf" in lower_tags or "webgpu" in lower_tags or "onnx" in lower_tags)
            and not (lower_tags & {"transformers", "diffusers", "pytorch", "safetensors"})
        )

        raw_data = {
            "name": canonical.split("/")[-1],
            "canonical_id": canonical,
            "url": web_url,
            "description": description,
            "license_spdx": license_spdx,
            "stars_or_likes": data.get("likes"),
            "downloads": data.get("downloads"),
            "archived": bool(data.get("disabled", False)),
            "last_updated": data.get("lastModified"),
            "primary_language": "Python" if is_python_ecosystem else None,
            "topics": [t for t in tags if not t.startswith(("license:", "region:", "arxiv:"))][:10],
            "hardware_notes": hw_notes,
            "estimated_vram_gb": est_vram,
            "quantized_vram_gb": q4_vram,
        }
        cache.set_json(
            "hf_audit", canonical.lower(), raw_data, ttl_seconds=settings.audit_cache_ttl_seconds
        )

    audit = ToolCandidateAudit(
        name=str(raw_data["name"]),
        source="huggingface",
        canonical_id=str(raw_data["canonical_id"]),
        url=str(raw_data["url"]),
        description=raw_data.get("description"),
        license_spdx=raw_data.get("license_spdx"),
        stars_or_likes=raw_data.get("stars_or_likes"),
        downloads=raw_data.get("downloads"),
        archived=bool(raw_data.get("archived", False)),
        last_updated=raw_data.get("last_updated"),
        primary_language=raw_data.get("primary_language"),
        topics=list(raw_data.get("topics") or []),
        hardware_notes=list(raw_data.get("hardware_notes") or []),
        estimated_vram_gb=raw_data.get("estimated_vram_gb"),
        quantized_vram_gb=raw_data.get("quantized_vram_gb"),
        mentioned_in_videos=list(mentioned_in_videos or []),
        compatibility=CompatibilityCheck(status="unknown", score=50.0),
    )
    audit.compatibility = evaluate_compatibility(audit, profile)
    return audit
