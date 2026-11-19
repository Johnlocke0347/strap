"""Locked dev-tune vs. held-out validation split and fair-play inspection guards."""

from __future__ import annotations

import pathlib
from typing import Any

import yaml

SPLIT_SEED: int = 20261119

HELD_OUT_TASKS: tuple[str, ...] = (
    "wind-diaphragm-shear",
    "frame-extension-method",
    "division-26-specifications",
    "cooling-water-flush-plan",
    "fill-compaction-acceptance",
    "solar-witness-test-package",
)

DEV_TASK_META: dict[str, dict[str, Any]] = {
    "data-hall-mep-routing": {
        "domain": "Mechanical engineering",
        "grading": "checks",
        "has_paper_score": False,
        "has_mcp": False,
    },
    "fire-test-validation-memo": {
        "domain": "Mechanical engineering",
        "grading": "rubric",
        "has_paper_score": False,
        "has_mcp": False,
    },
    "data-hall-mep-routing-offset": {
        "domain": "Mechanical engineering",
        "grading": "checks",
        "has_paper_score": False,
        "has_mcp": False,
    },
    "eor-review-corrections": {
        "domain": "Structural engineering",
        "grading": "checks-judge",
        "has_paper_score": True,
        "has_mcp": False,
    },
    "foundation-strategy": {
        "domain": "Civil engineering",
        "grading": "checks-judge",
        "has_paper_score": True,
        "has_mcp": False,
    },
    "landscape-sheet-revision": {
        "domain": "Civil engineering",
        "grading": "rubric",
        "has_paper_score": False,
        "has_mcp": False,
    },
    "data-center-site-model": {
        "domain": "Civil engineering",
        "grading": "checks",
        "has_paper_score": False,
        "has_mcp": False,
    },
    "engineers-estimate-check": {
        "domain": "Civil engineering",
        "grading": "rubric",
        "has_paper_score": False,
        "has_mcp": True,
    },
    "footing-settlement-verification": {
        "domain": "Civil engineering",
        "grading": "rubric",
        "has_paper_score": False,
        "has_mcp": True,
    },
    "solar-supplemental-review": {
        "domain": "Electrical engineering",
        "grading": "rubric",
        "has_paper_score": False,
        "has_mcp": True,
    },
    "solar-witness-test-package": {
        "domain": "Electrical engineering",
        "grading": "rubric",
        "has_paper_score": False,
        "has_mcp": True,
    },
    "frame-extension-method": {
        "domain": "Civil engineering",
        "grading": "checks",
        "has_paper_score": True,
        "has_mcp": False,
    },
    "fire-solve-convergence": {
        "domain": "Mechanical engineering",
        "grading": "rubric",
        "has_paper_score": False,
        "has_mcp": True,
    },
    "les-mesh-resolution": {
        "domain": "Mechanical engineering",
        "grading": "rubric",
        "has_paper_score": False,
        "has_mcp": True,
    },
    "mv-conveyance-study": {
        "domain": "Electrical engineering",
        "grading": "checks",
        "has_paper_score": True,
        "has_mcp": False,
    },
    "data-hall-device-takeoff": {
        "domain": "Electrical engineering",
        "grading": "checks",
        "has_paper_score": True,
        "has_mcp": False,
    },
    "division-26-specifications": {
        "domain": "Electrical engineering",
        "grading": "checks",
        "has_paper_score": True,
        "has_mcp": False,
    },
    "heat-rejection-life-cycle-cost": {
        "domain": "Mechanical engineering",
        "grading": "checks",
        "has_paper_score": True,
        "has_mcp": False,
    },
    "cooling-water-flush-plan": {
        "domain": "Mechanical engineering",
        "grading": "checks",
        "has_paper_score": True,
        "has_mcp": False,
    },
    "wind-diaphragm-shear": {
        "domain": "Structural engineering",
        "grading": "checks",
        "has_paper_score": True,
        "has_mcp": False,
    },
    "seismic-diaphragm-shear": {
        "domain": "Structural engineering",
        "grading": "checks",
        "has_paper_score": True,
        "has_mcp": False,
    },
    "roof-deck-design": {
        "domain": "Structural engineering",
        "grading": "checks",
        "has_paper_score": True,
        "has_mcp": False,
    },
    "fill-compaction-acceptance": {
        "domain": "Civil engineering",
        "grading": "rubric",
        "has_paper_score": False,
        "has_mcp": True,
    },
    "shoring-design-verification": {
        "domain": "Civil engineering",
        "grading": "rubric",
        "has_paper_score": False,
        "has_mcp": True,
    },
    "emergency-spillway-check": {
        "domain": "Civil engineering",
        "grading": "rubric",
        "has_paper_score": False,
        "has_mcp": True,
    },
    "pre-application-capacity-response": {
        "domain": "Electrical engineering",
        "grading": "rubric",
        "has_paper_score": False,
        "has_mcp": True,
    },
    "permission-to-operate-memo": {
        "domain": "Electrical engineering",
        "grading": "rubric",
        "has_paper_score": False,
        "has_mcp": True,
    },
    "backfeed-energization-reply": {
        "domain": "Electrical engineering",
        "grading": "rubric",
        "has_paper_score": False,
        "has_mcp": True,
    },
    "lv-cable-sizing": {
        "domain": "Electrical engineering",
        "grading": "checks-judge",
        "has_paper_score": True,
        "has_mcp": False,
    },
}

ALL_DEV_TASKS: tuple[str, ...] = tuple(DEV_TASK_META.keys())
_HELD_OUT_SET: frozenset[str] = frozenset(HELD_OUT_TASKS)
DEV_TUNE_TASKS: tuple[str, ...] = tuple(
    tid for tid in ALL_DEV_TASKS if tid not in _HELD_OUT_SET
)


def is_held_out(task_id: str) -> bool:
    """Returns True if `task_id` belongs to the locked held-out split."""
    return task_id in _HELD_OUT_SET


def task_split(task_id: str) -> str:
    """Classifies `task_id` into `'held_out'`, `'dev_tune'`, or `'mock'`."""
    if task_id in _HELD_OUT_SET:
        return "held_out"
    if task_id in DEV_TASK_META:
        return "dev_tune"
    return "mock"


def select_split(split: str) -> list[str]:
    """Returns ordered task IDs for `'dev_tune'`, `'held_out'`, or `'all'`."""
    if split == "dev_tune":
        return list(DEV_TUNE_TASKS)
    if split == "held_out":
        return list(HELD_OUT_TASKS)
    if split == "all":
        return list(ALL_DEV_TASKS)
    raise ValueError(f"Unknown split {split!r}; expected 'dev_tune', 'held_out', or 'all'")


def verify_against_dev_set_yaml(dev_set_path: pathlib.Path) -> None:
    """Asserts exact 29-task alignment between `DEV_TASK_META` and `eval/dev_set.yaml`."""
    data = yaml.safe_load(dev_set_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("tasks"), list):
        raise ValueError(f"Invalid dev_set.yaml format at {dev_set_path}")
    yaml_tasks = {t["id"]: t for t in data["tasks"]}
    if set(yaml_tasks) != set(ALL_DEV_TASKS):
        missing = sorted(set(yaml_tasks) - set(ALL_DEV_TASKS))
        extra = sorted(set(ALL_DEV_TASKS) - set(yaml_tasks))
        raise AssertionError(f"dev_set.yaml mismatch: missing={missing}, extra={extra}")
    for tid, meta in DEV_TASK_META.items():
        if yaml_tasks[tid]["domain"] != meta["domain"]:
            raise AssertionError(f"Domain mismatch for {tid}")
        if yaml_tasks[tid]["grading"] != meta["grading"]:
            raise AssertionError(f"Grading mismatch for {tid}")


def assert_not_held_out_for_inspection(task_id: str) -> None:
    """Firewall guard preventing per-task failure inspection on held-out tasks."""
    if is_held_out(task_id):
        raise PermissionError(
            f"Task {task_id!r} is in the locked held-out split (seed={SPLIT_SEED}); "
            "per-task failure or trajectory inspection is forbidden."
        )
