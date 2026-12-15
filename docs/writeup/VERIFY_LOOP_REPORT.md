# VERIFY_LOOP & SUBMIT_SMOKE Ablation Report

**Branch:** `verify-loop` (branched off frozen `5e1df45`; experiment commit `a5a6b11`, final default update commit on `verify-loop`; `main` at `42b4fd5` and `submission.yaml` untouched)  
**Model / Budget:** `accounts/fireworks/models/deepseek-v4p1-flash`, `MAX_AGENT_TURNS=60`, `COMPACT_AT_TOKENS=150000`, `TRACE_STDERR=1`, `$6.00` hard session cap (`$5.50` pre-launch abort triggered after run 17).  
**Baselines Reused:** Six matched `5e1df45` 60-turn `BASE` runs (`PA-FND`, `PA-MVC`, `PA-HRL`, `PA-MEPO`, `PA-SDS`, `PA-EOR`) are paired at `$0.00` marginal cost alongside two fresh `BASE` runs (`VL-BASE-WDS`, `VL-BASE-LCS`). Remaining unrun Wave 4 cells (`VL-SS-LCS`, Wave 4 `+both` on passing tasks, Wave 4 `+VL` on delivery tasks) were skipped at the `$5.50` budget gate (`—`).

---

## 1. Per-Task Results per Arm

Format: `score` (`mean_p` if available; turns / cache %; verdict).

| Task | `BASE` (`5e1df45` / `VL-BASE`) | `+SUBMIT_SMOKE` (`ss`) | `+VERIFY_LOOP` (`vl`) | `+both` (`vl+ss`) |
|---|---|---|---|---|
| `foundation-strategy` | **0.0000** (60t, 93.9%; `PA-FND`, `ERR_NO_SUBMISSION`) | **0.3156** (`mean_p=0.7891`, 60t, 92.2%; `valid=1.0`, 2 nudges) | — | **0.2125** (`mean_p=0.5312`, 60t, 93.5%; `valid=1.0`, `Δss=-0.1031`) |
| `mv-conveyance-study` | **0.0000** (60t, 94.8%; `PA-MVC`, `ERR_NO_SUBMISSION`) | **0.1114** (`mean_p=0.2889`, 60t, 92.5%; `valid=1`, 2 nudges) | — | **0.0767** (`mean_p=0.1987`, 60t, 92.1%; `valid=1`, `Δss=-0.0347`) |
| `heat-rejection-life-cycle-cost` | **0.0000** (60t, 92.3%; `PA-HRL`, `ERR_NO_SUBMISSION`) | **0.2500** (`valid=1.0`, 60t, 93.7%; 1 nudge) | — | **0.0000** (60t, 93.5%; `ERR_NO_SUBMISSION`, `Δss=-0.2500`) |
| `data-hall-mep-routing-offset` | **0.0000** (60t, 87.0%; `PA-MEPO`, `ERR_EXEC`) | **0.0000** (60t, 86.1%; `ERR_EXEC`, `ss` failed 2x at mid-run) | — | **0.0000** (60t, 90.5%; `ERR_VALIDATE` 200 IFC errs; cleared `ERR_EXEC`) |
| `wind-diaphragm-shear` | **0.1460** (`mean_p=0.3651`, 60t, 92.4%; `VL-BASE-WDS`) | **0.2206** (`mean_p=0.5516`, 60t, 87.2%; `+0.0746`) | **0.1333** (`mean_p=0.3333`, 60t, 86.0%; `-0.0127`) | — |
| `seismic-diaphragm-shear` | **0.1529** (`mean_p=0.3824`, 59t, 88.7%; `PA-SDS`) | **0.2235** (`mean_p=0.5588`, 60t, 89.7%; `+0.0706`) | **0.1882** (`mean_p=0.4706`, 60t, 94.2%; `+0.0353`) | — |
| `lv-cable-sizing` | **0.2478** (`mean_p=0.6195`, 60t, 90.4%; `VL-BASE-LCS`) | — | **0.2468** (`mean_p=0.6169`, 60t, 92.1%; `-0.0010`) | — |
| `eor-review-corrections` | **0.1769** (`mean_p=0.4422`, 60t, 93.8%; `PA-EOR`) | **0.1914** (`mean_p=0.4784`, 60t, 89.3%; `+0.0145`) | **0.2463** (`mean_p=0.6157`, 60t, 88.4%; `+0.0694`) | — |

### Matched Arm Summary Means
- **`+SUBMIT_SMOKE` vs `BASE` (4 delivery-failure targets: `FND, MVC, HRL, MEPO`):** `0.0000 -> 0.1693` (`+0.1693`; rescued 3/3 `ERR_NO_SUBMISSION` zeros).
- **`+SUBMIT_SMOKE` vs `BASE` (all 7 tested tasks):** `0.0680 -> 0.1875` (`+0.1195`; **0 regressions**, worst delta `+0.0000`).
- **`+VERIFY_LOOP` vs `BASE` (4 passing tasks: `WDS, SDS, LCS, EOR`):** `0.1809 -> 0.2036` (`+0.0227`; worst solo delta `-0.0127` on `WDS`).
- **`+both` vs `+SUBMIT_SMOKE` (4 delivery-failure targets):** `0.1693 -> 0.0723` (`-0.0970`; regressed 3/4 tasks by `> 0.03`: `FND -0.1031`, `MVC -0.0347`, `HRL -0.2500`).

---

## 2. Cost per Arm

All `17` paid runs in this session stayed strictly within the `$6.00` hard cap (`BUDGET_ABORT_550` halted before run 18 at `$5.6058` cumulative spend):

| Arm | Paid Runs | Agent USD | Judge Est. USD | Total USD | Mean USD / Run |
|---|---:|---:|---:|---:|---:|
| `BASE` (new `VL-BASE-WDS, LCS`) | 2 | `$0.6896` | `$0.0200` | `$0.7096` | `$0.3548` |
| `+SUBMIT_SMOKE` (`ss`) | 7 | `$2.2000` | `$0.0400` | `$2.2400` | `$0.3200` |
| `+VERIFY_LOOP` (`vl`) | 4 | `$1.5271` | `$0.0400` | `$1.5671` | `$0.3918` |
| `+both` (`vl+ss`) | 4 | `$1.0691` | `$0.0200` | `$1.0891` | `$0.2723` |
| **Total Session (`17` paid runs)** | **17** | **`$5.4858`** | **`$0.1200`** | **`$5.6058`** | **`$0.3298`** |

*(Prior 6 matched `5e1df45` `BASE` runs cost `$1.7629` in Phase A and were reused at `$0.00` here.)*

---

## 3. Flags to Ship (Decision Rule)

Decision rule: *keep a flag ON by default only if it raises the mean on its target tasks without lowering any task by more than `0.03`.*

- **`SUBMIT_SMOKE` -> SHIP ON (`"1"` default in `serve.py`):** Raises target-4 mean by `+0.1693` (`0.0000 -> 0.1693`) and all-7 mean by `+0.1195` (`0.0680 -> 0.1875`), with **zero regressions** across all 7 tested tasks (3 `ERR_NO_SUBMISSION` rescues plus improvements on all 3 tested passing tasks: `EOR +0.0145`, `WDS +0.0746`, `SDS +0.0706`).
- **`VERIFY_LOOP` -> LEAVE OFF (`"0"` default in `serve.py`):** While solo `+VL` raises the 4-task passing mean modestly (`0.1809 -> 0.2036`, worst solo delta `-0.0127`), enabling it alongside `SUBMIT_SMOKE` (`+both`) violates the regression threshold (`> 0.03` drop) on 3 of 4 delivery-failure tasks vs `+SUBMIT_SMOKE` alone (`HRL -0.2500`, `FND -0.1031`, `MVC -0.0347`), drives up average per-run token cost (`$0.3918` vs `$0.3200`), and is left gated behind `VERIFY_LOOP=1`.

---

## 4. Did `VERIFY_LOOP` Change Correctness or Only Exit Behavior?

`VERIFY_LOOP` primarily altered late-turn budget allocation and exit behavior rather than establishing an independent recomputation loop, with mixed effects on `mean_p` and zero improvement on hard-constraint gating. Across all `8` `VERIFY_LOOP=1` runs (`+vl` and `+both`), the deterministic harness check `run_verify_loop_check` returned `status="missing"` (`requirements.json` missing/invalid and/or `verify.py` never found) every time: only `VL-VL-WDS` (`req_tool=2, ver_tool=1`), `VL-VL-SDS` (`req_tool=1, ver_tool=0`), and `VL-VL-LCS` (`req_tool=0, ver_tool=3`) attempted helper creation, and none executed a passing `requirements.json + verify.py` pair within 60 turns. Where the turn-42/50 prompts shifted work toward late deliverable audit and cleanup, correctness `mean_p` rose on two passing tasks (`PA-EOR` `0.4422 -> 0.6157` and `PA-SDS` `0.3824 -> 0.4706`, lifting `score` `+0.0694` and `+0.0353`) and edged down on two (`WDS` `0.3651 -> 0.3333`, `LCS` `0.6195 -> 0.6169`), while `hard_pass_rate` / `hard_rate` remained **`0.0`** (with ungated `O'=0.0`) on every single run. Conversely, on tight 60-turn delivery-failure tasks (`+both`), forcing `requirements.json + verify.py` at turn 42 right after turn-33/43 empty-output recovery siphoned scarce build turns, cutting `mean_p` on `FND` (`0.7891 -> 0.5312`) and `MVC` (`0.2889 -> 0.1987`) and causing `HRL` to miss `submission.zip` altogether (`ERR_NO_SUBMISSION`).

---

## 5. Remaining Failure Modes

1. **Zero hard-constraint feasibility (`hard_pass_rate = 0.0` ceiling):** Every scored run (`FND`, `MVC`, `HRL`, `WDS`, `SDS`, `LCS`, `EOR`) earns partial `0.4 * p` credit while getting zero `0.6 * I[h=1] * O'` objective credit because at least one hard physical/register constraint fails across items or scenarios.
2. **IFC EXPRESS / geometry schema errors (`ERR_VALIDATE` on `MEPO`):** `SUBMIT_SMOKE` + `VERIFY_LOOP` caught runtime crashes (`ERR_EXEC` -> `ERR_VALIDATE` on `VL-BOTH-MEPO`), yet generated IFC4 files still failed `ifcopenshell.validate` with 200 EXPRESS/attribute violations (and standalone `VL-SS-MEPO` still broke syntax/state in turn 59–60 after mid-run smoke rounds).
3. **Late-turn helper overhead inside a 60-turn budget (`VERIFY_LOOP` completion gap):** With a 60-turn horizon, requesting both `requirements.json` and an independent `verify.py` at 70% turns is too late and heavy for `deepseek-v4p1-flash`, leaving 8/8 runs in `status="missing"` and hurting tight-budget builds when combined with early-stub recovery.
4. **Register & packaging forfeits under partial submissions (`MVC`, `HRL`):** Even when `SUBMIT_SMOKE` rescues `submission.zip`, rushed builds still forfeit hard register/package checks (`MVC` 3/5 circuits forfeited under `ss`, 5/5 under `both`; `HRL` `package_ok=False`).
5. **Unmeasured `SUBMIT_SMOKE` cell on `lv-cable-sizing` (`VL-SS-LCS`):** Aborted cleanly by the `$5.50` cap before launch (`$5.6058` actual).
