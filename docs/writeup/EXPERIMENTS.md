# Experiment Log & Ablation Analysis (`Johnlocke0347/strap`)

Machine-readable full ledger (44 completed runs): [`runs.json`](runs.json) and [`runs.csv`](runs.csv).

---

## 1. Harness Architecture & Stage-2 Wire-Safety Guarantees

[`serve.py`](../../serve.py) wraps the clean PLE Chat Completions / Responses baseline (`397c687`) with six strictly domain-agnostic, Stage-2 wire-safe interventions gated behind environment flags (`LENGTH_RECOVERY=1`, `COT_DISCIPLINE=1`, `CONVERGENCE_GUARD=1`, `VISION_READ=1`, `EXIT_AUDIT=1`, `EXIT_INVENTORY=1`, `MAX_AGENT_TURNS=120` default, `TRACE_STDERR=0` default), frozen at commit `5e1df45`:

1. **Zero model-family special cases:** [`submission.yaml`](../../submission.yaml) stays pinned to `google-cloud/claude-opus-5-5`. Zero `"claude" not in MODEL` branches exist anywhere in `serve.py`. `self.effort` is initialized once before the loop and never mutated mid-conversation (`supportsMidConvoEffort: False`).
2. **Claude-safe & Gemini-safe wire format (verified via `litellm==1.90.0` `AnthropicConfig` with `drop_params=False` and `VertexGeminiConfig` + `_transform_request_body` with `drop_params=True`):** `tool_choice` is strictly `"auto"` or `"none"`, `cache_control: {"type": "ephemeral"}` is placed on `content[-1]` text blocks for Claude (no-op on Gemini), zero forbidden parameters are sent, and broadened `IMAGE_UNSUPPORTED` patterns cleanly fall back text-only if an endpoint rejects multimodal role alternation.
3. **Strict role alternation & thinking-block integrity:** No synthetic `assistant` turns are injected; paired `image_url` user messages (`VISION_READ=1`) flush after tool batches with trailing `text` blocks and strip cleanly during compaction, while every recovery/audit/wrap-up user turn merges via `merge_user_content()`.
4. **Silent `0`-token deliverable inventory (`EXIT_INVENTORY=1`):** Runs a read-only 15s container probe (`EXIT_INVENTORY_SCRIPT`) before `EXIT_AUDIT` and once during the final-5 countdown to surface created/modified paths, byte sizes, `zipfile.testzip()` health, `.csv`/`.json`/`.pdf`/`.py` parse checks, and `ifcopenshell.validate` error counts.

---

## 2. Matched Controls (`n=5`) & Controlled Ablation Ladder (`deepseek-v4p1-flash` unless noted)

| Pair / Ablation | Mode | Task | Grading | Unmodified / Prior Score | STRAP / Next Score | Turns (`Prior -> Next`) | Cost (`Prior -> Next`) | Outcome Summary |
|---|---|---|---|---:|---:|---:|---:|---|
| **CTRL-FTVM -> AB5-FTVM** | Baseline vs STRAP | `fire-test-validation-memo` | `rubric` | `0.0000` | **`0.6442`** | 105 -> 56 | `$0.6246` -> `$0.2465+$0.02j` | `0/208` (thrash) -> `134/208` pts; 2.3x cheaper |
| **CTRL-RDD-LR0 -> AB3b-RDD** | Baseline vs STRAP | `roof-deck-design` | `checks` | `0.0000` | **`0.2667`** | 38 -> 74 | `$0.1740` -> `$0.7750` | `ERR_NO_SUBMISSION` -> `valid=1, O_raw=0.6865` |
| **CTRL-PA1 -> PA-CWF** | Baseline vs STRAP | `cooling-water-flush-plan` | `checks` | `0.0000` | **`0.2444`** | 100 -> 59 | `$0.3851` -> `$0.3855` | `ERR_NO_SUBMISSION` -> `valid=1.0 (ok)` |
| **CTRL-PA2 -> PA-EOR** | Baseline vs STRAP | `eor-review-corrections` | `checks-judge` | `0.0000` | **`0.1769`** | 100 -> 60 | `$0.2619` -> `$0.2198+$0.02j` | `ERR_NO_SUBMISSION` -> `valid=1.0 (34 items)` |
| **R0 -> AB3-DCSM** | Baseline vs STRAP | `data-center-site-model` | `checks` | `0.0000` | `0.0000` | 6 -> 71 | `$0.1193` -> `$0.8050` | `file:no_buildings` -> `1_schema PASS` (7-bldg IFC) |
| **P3-WDS -> AB3b-WDS** | CG v1 -> v2 | `wind-diaphragm-shear` | `checks` | `0.0000` | **`0.1492`** | 60 -> 60 | `$0.2382` -> `$0.2447` | Compaction-proof countdown -> `56.4 KB` zip |
| **P3-FTVM -> AB3b-FTVM** | CG v1 -> v2 | `fire-test-validation-memo` | `rubric` | `0.0000` | **`0.5769`** | 60 -> 59 | `$0.2200+$0.02j` -> `$0.2199+$0.02j` | Final-5 countdown flipped `NO_OUTPUT` -> `120/208` |
| **AB3b-FTVM -> AB5-FTVM** | +`VISION`+`EXIT_AUDIT` | `fire-test-validation-memo` | `rubric` | `0.5769` | **`0.6442`** | 59 -> 56 | `$0.2199+$0.02j` -> `$0.2465+$0.02j` | T19 PNG read + T50 audit: `+14.0` pts |
| **AB2-RDD -> AB3b-RDD** | CoT -> CG v2 | `roof-deck-design` | `checks` | `0.2286` | **`0.2667`** | 364 -> 74 | `$1.9978` -> `$0.7750` | Automated cap: `+0.0381` at `2.6x` lower cost |

- **`n=5` Matched Mean Delta (Baseline -> STRAP):** **`0.0000 -> 0.2664` (`+0.2664`, `4/5` non-zero vs `0/5` controls)**.
- **Intervention 5b (`EXIT_INVENTORY=1` at `5e1df45`) Verification:** Ran cleanly (`inv >= 1`) in `0.3–0.5 s` across all `18` `5e1df45` trials with zero harness errors; `PA-D26` (`0.1869`) and `P4b-QWEN-FTVM` (`0.6442`) both triggered `EXIT_AUDIT` paired with automated deliverable inventory. On `AB5b-MEP` (`0.0000`, `glm-5p3-flash`, `80t`, `$0.2916`), `EXIT_INVENTORY` correctly flagged `solution.py (10205 B): py syntax ok` while `solution.py` later hit a script `TypeError`; on `AB5b-LCS` (`0.2514`, `deepseek-v4p1-flash`, `80t`, `$0.5267+$0.02j`), `EXIT_INVENTORY` confirmed `wire_schedule.csv (8291 B): csv ok (33 rows)`.

---

## 3. Complete 17/17 Single-Container Dev Coverage (`deepseek-v4p1-flash` T60–T80; `AB5b-MEP` on `glm-5p3-flash` T80)

All 17 single-container tasks in `/tmp/ple/eval/dev_set.yaml` are now benchmarked (`11/17 = 64.7%` non-zero, **mean `0.2069`** across representative 60–80t runs; the remaining 12 World/MCP `rubric` tasks in `dev_set.yaml` require `docker-compose` / Harbor `configs/` blocked on DevBox by missing `CONFIG_NFT_REDIR`):

| # | Task ID | Discipline | Grading | Run ID | Score | Verdict / Failure Mode | Turns (`le`) | Cache % | Cost |
|---:|---|---|---|---|---:|---|---:|---:|---:|
| 1 | `landscape-sheet-revision` | Civil | `rubric` | `P3-LSR` | **`0.9481`** | `rubric 73.0/77.0` | 58 (0) | 92.4% | `$0.2805+$0.02j` |
| 2 | `fire-test-validation-memo` | Mechanical | `rubric` | `AB5-FTVM` | **`0.6442`** | `rubric 134.0/208.0` | 56 (1) | 93.5% | `$0.2465+$0.02j` |
| 3 | `frame-extension-method` | Civil | `checks` | `P3-FEM` | **`0.4391`** | `valid=1.0` (`31/31` items) | 60 (1) | 94.7% | `$0.2970` |
| 4 | `lv-cable-sizing` | Electrical | `checks-judge` | `AB5-LCS` | **`0.2738`** | `valid=1.0` (`mean_p=0.684`, `F23=True`) | 60 (0) | 89.2% | `$0.3927+$0.02j` |
| 5 | `roof-deck-design` | Structural | `checks` | `AB3b-RDD` | **`0.2667`** | `valid=1` (`O_raw=0.6865`, `mean_h=0.651`) | 74 (1) | 81.1% | `$0.7750` |
| 6 | `cooling-water-flush-plan` | Mechanical | `checks` | `PA-CWF` | **`0.2444`** | `valid=1.0 (ok)` | 59 (4) | 94.1% | `$0.3855` |
| 7 | `division-26-specifications` | Electrical | `checks` | `PA-D26` | **`0.1869`** | `valid=1` (`4` sections, `EA` fired T60) | 60 (0) | 93.8% | `$0.2404` |
| 8 | `eor-review-corrections` | Structural | `checks-judge` | `PA-EOR` | **`0.1769`** | `valid=1.0` (`34` items, `mean_h=0.386`) | 60 (0) | 93.8% | `$0.2198+$0.02j` |
| 9 | `seismic-diaphragm-shear` | Structural | `checks` | `PA-SDS` | **`0.1529`** | `valid=1.0` (`mean_p=0.3824`, `O'=0.7482`) | 59 (0) | 88.7% | `$0.3824` |
| 10 | `wind-diaphragm-shear` | Structural | `checks` | `AB3b-WDS` | **`0.1492`** | `valid=1.0` (`mean_p=0.373`, `O_raw=0.6053`) | 60 (0) | 93.4% | `$0.2447` |
| 11 | `data-hall-device-takeoff` | Electrical | `checks` | `PA-DTO` | **`0.0348`** | `valid=1.0` (`p=2/23`, `O'=1.0`) | 60 (0) | 95.4% | `$0.1220` |
| 12 | `data-center-site-model` | Civil | `checks` | `AB3-DCSM` | `0.0000` | `1_schema PASS; 2_geometry FAIL` (3 overlaps) | 71 (9) | 88.9% | `$0.8050` |
| 13 | `data-hall-mep-routing` | Mechanical | `checks` | `AB5b-MEP` | `0.0000` | `ERR_EXEC` (`solution.py` `TypeError`, GLM T80) | 80 (0) | 89.3% | `$0.2916` |
| 14 | `data-hall-mep-routing-offset` | Mechanical | `checks` | `PA-MEPO` | `0.0000` | `ERR_EXEC` (`solution.py` `TypeError`) | 60 (1) | 87.0% | `$0.3859` |
| 15 | `foundation-strategy` | Civil | `checks-judge` | `PA-FND` | `0.0000` | `ERR_NO_SUBMISSION` (T60 cap) | 60 (1) | 93.9% | `$0.2886` |
| 16 | `mv-conveyance-study` | Electrical | `checks` | `PA-MVC` | `0.0000` | `ERR_NO_SUBMISSION` (`build/gen.py` only) | 60 (0) | 94.8% | `$0.1858` |
| 17 | `heat-rejection-life-cycle-cost` | Mechanical | `checks` | `PA-HRL` | `0.0000` | `ERR_NO_SUBMISSION` (T60 cap) | 60 (0) | 92.3% | `$0.2804` |
| **Mean / Total** | **17 tasks** | **4 fields** | **All 3** | **11/17 > 0** | **`0.2069`** | **6 zeros: 3 `NO_SUBMISSION`, 2 `ERR_EXEC`, 1 `2_geo`** | — | **91.3% avg** | **`$5.92`** |

*(5-task Phase 3–5 stratified DeepSeek slice mean: **`0.4909`** across `P3-LSR`, `AB5-FTVM`, `P3-FEM`, `AB5-LCS`, `AB3b-WDS`. Substituting `AB5b-LCS` `0.2514` at T80 gives 17-task mean `0.2055`.)*

---

## 4. Cross-Model Generalizability Across 3 Distinct Families (`8bda053` & `5e1df45`)

| Task ID (`Grading`) | `deepseek-v4p1-flash` | `glm-5p3-flash` | `qwen4-max` (`50t`) | Highlights |
|---|---|---|---|---|
| `landscape-sheet-revision` (`rubric`) | **`0.9481`** (`58t`, `$0.3005`) | **`0.7532`** (`26t`, `$0.0805`) | **`0.6623`** (`16t`, `$0.3077`) | `3/3` families pass cleanly (`P4-GLM-LSR` `$0.08` global Pareto anchor) |
| `fire-test-validation-memo` (`rubric`) | **`0.6442`** (`56t`, `$0.2665`) | *(not run)* | **`0.6442`** (`16t`, `$0.2675`) | **Qwen matched DeepSeek** (`134/208` pts) in just `16` turns (`EXIT_AUDIT` T14) |
| `frame-extension-method` (`checks`) | **`0.4391`** (`60t`, `$0.2970`) | **`0.3441`** (`60t`, `$0.2733`) | *(not run)* | GLM delivered `31/31` valid items cleanly (`P4b-GLM-FEM`) |
| `cooling-water-flush-plan` (`checks`) | `0.2444` (`59t`, `$0.3855`) | `0.0000` (`60t`, `$0.2363`) | **`0.3389`** (`50t`, `$1.3619`) | **Qwen beat DeepSeek by `+0.0945`** (`valid=1.0`) |
| `lv-cable-sizing` (`checks-judge`) | `0.2738` (`60t`, `$0.4127`) | `0.0000` (`60t`, `$0.1973`) | **`0.2842`** (`46t`, `$1.4614`) | **Qwen beat DeepSeek** (`mean_p=0.7104`) with natural T46 `stop` |
| `eor-review-corrections` (`checks-judge`) | **`0.1769`** (`60t`, `$0.2398`) | `0.0000` (`60t`, `$0.1212`) | *(not run)* | DeepSeek packaged valid `output/` (`34` items); GLM stopped at T60 pre-pack |
| `wind-diaphragm-shear` (`checks`) | **`0.1492`** (`60t`, `$0.2447`) | `0.0000` (`60t`, `$0.2516`) | *(not run)* | Countdown rescued DeepSeek; GLM stalled on FE meshing |

---

## 5. Complete Stage-1 Fireworks Spend Ledger (`44` Runs + Overhead)

- **Prior Session 1 (`5` runs: `R0`, `R1`, `R2`, `AB1-DCSM`, `AB1-RDD`):** **`$1.4920`**
- **Session 2 Overhead (`kit-check-smoke`, interrupted non-daemon Harbor `AB2-DCSM-k600`, live vision probes):** **`$0.1230`**
- **Session 2 Completed Agent Runs (`21` prior runs + `18` `5e1df45` wave runs = `39` agent runs):** **`$15.4944`**
- **Session 2 Judge Estimates (`12` runs where LLM judge ran × `$0.02` allowance):** **`$0.2400`**
- **`5e1df45` Wave Incremental Spend (`18` runs: `AB5b`, Phase A, Phase B, Phase C):** **`$6.2563`** *(strictly below `$11.50` cap)*
- **Combined Stage-1 Total (`44` completed runs + overhead):** **`$17.3494`**
