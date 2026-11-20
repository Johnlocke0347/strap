# STRAP Phase 2 protocol: hard-gate failures on `data-center-site-model`

**Question.** Does giving the agent a deterministic IFC validator (and forcing a repair loop) raise hard-gate pass rate and score?

**Fixed across arms:** task, model (real Gemini 3.8 Flash, no fallback), COMPACT_AT_TOKENS, MAX_OUTPUT_TOKENS, tool timeout, token/time budget. Verify the model by logging the `model` field of every proxy response; abort the experiment if it ever differs.

| Arm | HARNESS_MODE | What changes |
|---|---|---|
| A baseline | baseline | nothing |
| B validator | validate | `ifc_validate.py` available (needs no deps); agent may call it |
| C validator+gate | validate_gate | B, plus the harness refuses `done` until the validator passes or N=5 repair attempts are used |

Optional diagnostic D (not a harness arm): run `ifc_validate.py --autofix` on each baseline output, then grade. Shows how much of the loss is purely mechanical.

**Per trial record:** arm, seed/run id, model id returned, gate pass, verdict, gate error codes, score, tokens in/out/cache, wall time, tool calls, number of validator calls, repair attempts. `collect_results.py` produces the gate fields from verifier `metrics.json` directly.

**Run order:** 5 x A, then 5 x B, then 5 x C, interleaved if you can (A,B,C,A,B,C...) to spread API drift and time-of-day effects.

**Decision rules (set before running):**
- Baseline gate pass >= 4/5: gate isn't the bottleneck here; stop and pick a harder task.
- C beats A on gate pass AND mean score: report it, with n and CI. Say "on this one task".
- C raises gate pass but not score: the finding is "gates pass, quality is the next bottleneck."
- B ~ C: the repair loop adds nothing; the validator alone is enough.

**Not claimed even if it works:** generalization beyond one task, or beyond this model. Next step then is 3+ tasks.
