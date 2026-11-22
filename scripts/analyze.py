#!/usr/bin/env python3
"""analyze.py - compare arms, excluding infra_error trials from pass/score stats."""

from __future__ import annotations

import json
import math
import sys
from collections import Counter, defaultdict
from typing import Any


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Computes a Wilson binomial confidence interval `(low, high)`."""
    if n == 0:
        return (0.0, 0.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def fisher(a: int, b: int, c: int, d: int) -> float:
    """Computes two-sided Fisher exact p-value for a 2x2 table `[[a,b],[c,d]]`."""
    n = a + b + c + d
    if n == 0:
        return 1.0
    r1, c1 = a + b, a + c

    def pm(x: int) -> float:
        return math.comb(r1, x) * math.comb(n - r1, c1 - x) / math.comb(n, c1)

    p0 = pm(a)
    return sum(pm(x) for x in range(max(0, c1 - (n - r1)), min(r1, c1) + 1) if pm(x) <= p0 + 1e-12)


def analyze_files(paths: list[str]) -> str:
    """Builds a summary report excluding `infra_error=True` trials from accuracy stats."""
    valid_arms: dict[str, list[dict[str, Any]]] = defaultdict(list)
    infra_arms: dict[str, list[dict[str, Any]]] = defaultdict(list)
    unreadable_arms: dict[str, int] = defaultdict(int)
    arm_order: list[str] = []

    for fn in paths:
        with open(fn, encoding="utf-8") as fh:
            for line in fh:
                if not line.strip():
                    continue
                r = json.loads(line)
                arm = str(r.get("arm") or "unknown")
                if arm not in arm_order:
                    arm_order.append(arm)
                if "error" in r:
                    unreadable_arms[arm] += 1
                elif r.get("infra_error"):
                    infra_arms[arm].append(r)
                else:
                    valid_arms[arm].append(r)

    lines: list[str] = [
        f"{'arm':<14}{'n':>3} {'infra':>5} {'gate pass':>10} {'95% CI':>14} "
        f"{'mean score':>11}  top gate errors"
    ]
    for arm in arm_order:
        rs = valid_arms[arm]
        n_valid = len(rs)
        n_infra = len(infra_arms[arm])
        if n_valid == 0:
            lines.append(
                f"{arm:<14}{0:>3} {n_infra:>5} {'0/0':>10} {'[0.00,0.00]':>14} "
                f"{'n/a':>11}  {{}}"
            )
            continue
        k = sum(1 for r in rs if r.get("gate_pass"))
        lo, hi = wilson(k, n_valid)
        sc = [float(r.get("score") or 0.0) for r in rs]
        errs = Counter(e for r in rs for e in (r.get("gate_errors") or []))
        verdicts = Counter(str(r.get("verdict") or "UNKNOWN") for r in rs)
        lines.append(
            f"{arm:<14}{n_valid:>3} {n_infra:>5} {f'{k}/{n_valid}':>10} "
            f"[{lo:.2f},{hi:.2f}] {sum(sc) / n_valid:>11.3f}  "
            f"verdicts={dict(verdicts)}  top_errors={dict(errs.most_common(3))}"
        )

    total_infra = sum(len(v) for v in infra_arms.values())
    if total_infra or any(unreadable_arms.values()):
        lines.append("")
        lines.append(f"Excluded infra_error trials total: {total_infra}")
        for arm in arm_order:
            if infra_arms[arm]:
                statuses = Counter(
                    str(r.get("infra_error_status") or "unknown") for r in infra_arms[arm]
                )
                lines.append(
                    f"  {arm}: {len(infra_arms[arm])} infra_error (statuses={dict(statuses)})"
                )
            if unreadable_arms[arm]:
                lines.append(f"  {arm}: {unreadable_arms[arm]} unreadable metrics rows")

    if valid_arms.get("baseline"):
        b = valid_arms["baseline"]
        kb = sum(1 for r in b if r.get("gate_pass"))
        for arm in arm_order:
            if arm == "baseline" or not valid_arms[arm]:
                continue
            rs = valid_arms[arm]
            k = sum(1 for r in rs if r.get("gate_pass"))
            p = fisher(k, len(rs) - k, kb, len(b) - kb)
            lines.append(
                f"{arm} vs baseline (excl. infra_error): "
                f"gate pass {k}/{len(rs)} vs {kb}/{len(b)}, Fisher exact p={p:.3f}"
            )

    lines.append(
        "\nNote: with n~5/arm only large effects (e.g. 0/5 vs 4/5) reach p<0.05. "
        "One task => no claim beyond this task."
    )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint."""
    args = sys.argv[1:] if argv is None else argv
    if not args:
        print("Usage: python analyze.py trials.jsonl [more.jsonl ...]", file=sys.stderr)
        return 2
    print(analyze_files(args))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
