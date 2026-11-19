"""Model token pricing table and USD cost estimation utilities."""

from __future__ import annotations

import dataclasses
import json
import pathlib


@dataclasses.dataclass(frozen=True)
class ModelPricing:
    """Per-1M-token USD rates for uncached input, cache read, and output tokens."""

    input_per_m: float
    cache_read_per_m: float
    output_per_m: float
    verified: bool = False
    note: str = ""


# Rates marked verified=False are provisional estimates pending verification of
# Kaggle's exact Stage 2 list-price table (see OPEN_QUESTIONS.md Section A.1).
DEFAULT_PRICING: dict[str, ModelPricing] = {
    "claude-opus-5-5": ModelPricing(
        input_per_m=4.00,
        cache_read_per_m=0.20,
        output_per_m=20.00,
        verified=False,
        note="Provisional estimate from public launch pricing; verify on Kaggle.",
    ),
    "gemini-4-argon": ModelPricing(
        input_per_m=2.00,
        cache_read_per_m=0.20,
        output_per_m=10.00,
        verified=False,
        note="Provisional estimate from public launch pricing; verify on Kaggle.",
    ),
    "gemini-3.8-flash": ModelPricing(
        input_per_m=0.30,
        cache_read_per_m=0.03,
        output_per_m=2.50,
        verified=False,
        note="Provisional placeholder; verify on Kaggle.",
    ),
    "gemini-3.1-pro-preview": ModelPricing(
        input_per_m=2.00,
        cache_read_per_m=0.20,
        output_per_m=12.00,
        verified=False,
        note="Provisional placeholder; verify on Kaggle.",
    ),
    "glm-5.2": ModelPricing(
        input_per_m=1.00,
        cache_read_per_m=0.10,
        output_per_m=4.00,
        verified=False,
        note="Provisional placeholder; verify on Kaggle.",
    ),
    "gpt-oss-120b": ModelPricing(
        input_per_m=0.15,
        cache_read_per_m=0.015,
        output_per_m=0.60,
        verified=False,
        note="Provisional placeholder; verify on Kaggle.",
    ),
    "gemma-4-26b": ModelPricing(
        input_per_m=0.10,
        cache_read_per_m=0.01,
        output_per_m=0.40,
        verified=False,
        note="Provisional placeholder; verify on Kaggle.",
    ),
    "llama-4-maverick": ModelPricing(
        input_per_m=0.10,
        cache_read_per_m=0.01,
        output_per_m=0.40,
        verified=False,
        note="Provisional placeholder; verify on Kaggle.",
    ),
    "mock-model": ModelPricing(
        input_per_m=0.0,
        cache_read_per_m=0.0,
        output_per_m=0.0,
        verified=True,
        note="Offline local mock model.",
    ),
}


def normalize_model_name(model: str) -> str:
    """Strips optional provider prefix (e.g. `google-cloud/`) from `model`."""
    cleaned = model.strip()
    if "/" in cleaned:
        return cleaned.split("/", 1)[1]
    return cleaned


def load_pricing(pricing_file: pathlib.Path | None = None) -> dict[str, ModelPricing]:
    """Loads pricing table, applying optional JSON overrides from `pricing_file`."""
    table = dict(DEFAULT_PRICING)
    if pricing_file is None:
        return table
    raw = json.loads(pricing_file.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Expected JSON object in pricing file {pricing_file}")
    for key, val in raw.items():
        if not isinstance(val, dict):
            raise ValueError(f"Pricing entry for {key!r} must be a JSON object")
        table[normalize_model_name(key)] = ModelPricing(
            input_per_m=float(val["input_per_m"]),
            cache_read_per_m=float(val.get("cache_read_per_m", 0.0)),
            output_per_m=float(val["output_per_m"]),
            verified=bool(val.get("verified", True)),
            note=str(val.get("note", "")),
        )
    return table


def estimate_cost_usd(
    model: str,
    input_tokens: int,
    output_tokens: int,
    cache_read_tokens: int = 0,
    pricing: dict[str, ModelPricing] | None = None,
) -> tuple[float | None, bool]:
    """Estimates USD cost and returns `(cost_usd, is_estimated)`.

    `input_tokens` represents total prompt tokens (including cache reads, matching
    OpenAI Chat Completions and PLE `usage` frame conventions).
    """
    table = DEFAULT_PRICING if pricing is None else pricing
    key = normalize_model_name(model)
    entry = table.get(key)
    if entry is None:
        return (None, True)
    total_in = max(0, int(input_tokens))
    cached = min(total_in, max(0, int(cache_read_tokens)))
    uncached = total_in - cached
    out = max(0, int(output_tokens))
    cost = (
        (uncached * entry.input_per_m)
        + (cached * entry.cache_read_per_m)
        + (out * entry.output_per_m)
    ) / 1_000_000.0
    return (round(cost, 6), not entry.verified)
