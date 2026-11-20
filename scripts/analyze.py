#!/usr/bin/env python3
"""analyze.py - compare arms. python analyze.py trials.jsonl [more.jsonl ...]"""
import json, sys, math
from collections import defaultdict, Counter

def wilson(k, n, z=1.96):
    if n == 0: return (0, 0)
    p = k / n; d = 1 + z*z/n
    c = (p + z*z/(2*n)) / d; h = z*math.sqrt(p*(1-p)/n + z*z/(4*n*n)) / d
    return (max(0, c-h), min(1, c+h))

def fisher(a, b, c, d):  # two-sided, [[a,b],[c,d]]
    n = a+b+c+d; r1, c1 = a+b, a+c
    def pm(x): return math.comb(r1, x)*math.comb(n-r1, c1-x)/math.comb(n, c1)
    p0 = pm(a)
    return sum(pm(x) for x in range(max(0, c1-(n-r1)), min(r1, c1)+1) if pm(x) <= p0+1e-12)

arms = defaultdict(list)
for fn in sys.argv[1:]:
    for line in open(fn):
        r = json.loads(line)
        if "error" not in r: arms[r["arm"]].append(r)

print(f"{'arm':<14}{'n':>3} {'gate pass':>10} {'95% CI':>14} {'mean score':>11}  top gate errors")
for arm, rs in arms.items():
    k = sum(r["gate_pass"] for r in rs); lo, hi = wilson(k, len(rs))
    sc = [r["score"] or 0 for r in rs]
    errs = Counter(e for r in rs for e in r["gate_errors"])
    print(f"{arm:<14}{len(rs):>3} {k:>5}/{len(rs):<4} [{lo:.2f},{hi:.2f}] {sum(sc)/len(sc):>11.3f}  {dict(errs.most_common(3))}")

names = list(arms)
if "baseline" in arms:
    b = arms["baseline"]; kb = sum(r["gate_pass"] for r in b)
    for arm in names:
        if arm == "baseline": continue
        rs = arms[arm]; k = sum(r["gate_pass"] for r in rs)
        p = fisher(k, len(rs)-k, kb, len(b)-kb)
        print(f"{arm} vs baseline: gate pass {k}/{len(rs)} vs {kb}/{len(b)}, Fisher exact p={p:.3f}")
print("\nNote: with n~5/arm only large effects (e.g. 0/5 vs 4/5) reach p<0.05. One task => no claim beyond this task.")
