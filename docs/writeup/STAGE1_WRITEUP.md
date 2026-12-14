# STRAP: Domain-Agnostic Execution Control, Visual Inspection, and Pre-Exit Verification for Physical Engineering Agents

**Executive Abstract.** Physical-engineering agents rarely fail on Stage-1 baselines due to physics knowledge alone; `TRACE_JSONL` forensics show they die in four repeatable harness loops: silent exits after empty 32K hidden-CoT cutoffs, multi-turn arithmetic CoT spirals, context compaction erasing turn-budget awareness before packaging deliverables, and multimodal blindness or silent format omissions on binary drawings and schemas. **STRAP** (`Johnlocke0347/strap`, frozen [`serve.py`](../../serve.py) at `5e1df45`) wraps the clean PLE Chat/Responses baseline in six strictly domain-agnostic, environment-gated interventions—`LENGTH_RECOVERY`, `COT_DISCIPLINE`, `CONVERGENCE_GUARD`, `VISION_READ`, `EXIT_AUDIT`, and `EXIT_INVENTORY`—without model-family forks, mid-run `reasoning_effort` edits, or synthetic `assistant` turns. Across **`44` controlled runs** (`$17.3494` cumulative Fireworks spend) spanning three model families (`deepseek-v4p1-flash`, `glm-5p3-flash`, `qwen4-max`) and all three PLE grading modes (`rubric`, `checks`, `checks-judge`), STRAP lifts a matched `n=5` unmodified-baseline mean from **`0.0000` (`0/5`) to `0.2664` (`4/5` non-zero)**, achieves **`0.4909` (`5/5` non-zero)** on a 5-task cross-discipline slice, and completes **`17/17` single-container dev tasks** with **`11/17` (`64.7%`) non-zero** (**mean `0.2069`**). Both `google-cloud/claude-opus-5-5` (pinned in [`submission.yaml`](../../submission.yaml)) and `google-cloud/gemini-4-neon` pass offline `litellm==1.90.0` wire verification and `kit validate`.

---

## 1. Failure-Mode Taxonomy & Domain-Agnostic Architecture

Unmodified baseline runs (`R0`/`R1`/`R2`, `CTRL-RDD-LR0`, `CTRL-FTVM`, `CTRL-PA1`, `CTRL-PA2`) scored `0.0000` (`0/5` on matched controls) despite `93%–96%` KV-cache hit rates because of structural loop failures observed in `TRACE_JSONL`:

![STRAP Harness Architecture](figures/fig0_architecture.png)

| Failure Mode Observed in Baseline Traces | Env-Gated Intervention | Mechanism & Causal Ablation Evidence |
|---|---|---|
| Empty 32K CoT `finish="length"` (`calls=[]`) causes 3x identical nudges and T05–T06 exit (`R0`/`R1`/`R2`) | **`LENGTH_RECOVERY=1`** (`b2ddce9`) | Appends non-empty recovery prompt (tail snippet on `attempt=1` only) + caps consecutive cutoffs (`MAX_LENGTH_CUTS=4`). Extends `AB1-DCSM`/`RDD` to `24` turns. |
| Hand-computed snow/geometry CoT spirals burn `88%–97%` of output tokens without writing deliverables | **`COT_DISCIPLINE=1`** (`5cb9f56`) | Tightens `SYSTEM` (code math + early baseline file) + cumulative `total_length_cuts` cap (`8`). Flips `roof-deck-design`: `CTRL-RDD-LR0` (`0.0000`) -> `AB2-RDD` (`0.2286`). |
| Tail re-priming re-triggers CoT; `compact()` drops turn-budget cues before `output/` packaging (`P3-FTVM`/`WDS`) | **`CONVERGENCE_GUARD=1`** (`2e21625`, `8bda053`) | Omits CoT tail on `attempt >= 2`; adds `MAX_AGENT_TURNS`, 75% advisory, reset on `compact()`, and final-5 countdown. `AB3-DCSM` passes `1_schema`; `AB3b-FTVM` (`0.5769`) & `AB3b-WDS` (`0.1492`). |
| Raster-only PNG drawing sheets return `"is a binary file"` from `read_file` | **`VISION_READ=1`** (`184eee0`) | Magic-byte PNG/JPEG/GIF/WEBP detection (`<=3 MB`) queued as paired `user` `image_url` message with `cache_control` on trailing text; strips older images on `compact()`; 400 fallback. `12` sheets read cleanly on `AB4-MEP`; section PNG read at T19 on `AB5-FTVM`. |
| Near-complete memos/schedules omit verbatim clauses or CSV units on final stop | **`EXIT_AUDIT=1`** (`184eee0`) | Single-shot natural-stop verification checklist against `Task.md` when `>= 2` turns remain. `AB3b-FTVM` (`0.5769`) -> `AB5-FTVM` (`0.6442`, `+14/208` rubric pts). |
| Broken ZIP/CSV/PDF/IFC artifacts discovered only post-exit | **`EXIT_INVENTORY=1`** (`5e1df45`) | Silent `15s` container probe (`0` LLM tokens) before `EXIT_AUDIT` and once in final-5 countdown reporting file sizes, ZIP `testzip()`, CSV/JSON/PDF/Python syntax, and `ifcopenshell.validate`. |

All six flags default `"1"` (`TRACE_STDERR="0"`), leaving [`submission.yaml`](../../submission.yaml) clean (`egress: none`). Every change operates solely at turn-lifecycle, tool-output, or `SYSTEM` level, ensuring zero task overfitting.

---

## 2. Engineering Reasoning Walkthrough: Licensed PE vs. `AB5-FTVM`

To inspect engineering reasoning beyond raw score deltas, we compare a licensed fire-protection PE against unmodified `CTRL-FTVM` and `AB5-FTVM` on `fire-test-validation-memo` (`CFDME-2025-041_Ocotillo_WUI`, `208` rubric points):

- **Licensed PE workflow:** A fire-protection PE first inspects the certified ASTM E119 assembly drawing (`OAS_wall_assembly_section.png`) to confirm as-tested dimensions (`50/205/305` mm masonry wythes, `3.8` mm ties @ `600` mm o.c., `25` mm embedment) match the FDS/OpenFOAM input (`OAS-WUI-01_revC`, isolating unbuilt `revD`). Next, the PE computes validation error `E = S - D` (`131 - 118 = +13` min) against acceptance criterion `|E| <= 11.8` min (`10%` of `D = 118` min) and validation uncertainty `u_val = ±9` min—concluding the model fails validation, rejecting an unverified `129`-min vendor claim, isolating thermal-lag rework (`not been started`), barring wildfire extrapolation beyond ASTM E119, restricting certification sign-off to Red Butte and Ironwood PE `#45106`, and auditing every deliverable table for physical units before stamp.
- **Unmodified `CTRL-FTVM` failure (`0.0000`, `105` turns, `$0.6246`):** Without `COT_DISCIPLINE` or turn-budget convergence, the agent repeatedly sliced `log.snappyHexMesh_20251009.txt` line-by-line, compacted context every ~2 turns (`87.2%` cache), and hit T105 without ever creating `/app/files/output/`.
- **STRAP `AB5-FTVM` trajectory (`0.6442`, `134.0/208.0` pts, `56` turns, `$0.2465 + $0.02j`):** After reading project PDFs and logs cleanly via `bash`, `AB5-FTVM` inspected `OAS_wall_assembly_section.png` (`289,507` B) visually at Turn 19 (`VISION_READ=1`), recovered immediately from a Turn 32 `32K` reasoning cutoff into `bash` code (`COT_DISCIPLINE`), and built `.docx`, `.pdf`, `.csv`, and `Bianca_paragraph_20251010.txt` over Turns 37–49. At Turn 50 (`10` turns remaining), the agent attempted a premature `stop`. Single-shot **`EXIT_AUDIT`** injected the contract verification prompt; over Turns 51–55, programmatic checks caught two concrete omissions (`AssertionError`: missing exact phrase `"not been started"` in `.docx` and `units ok False` in the rollup `.csv`), patched all artifacts, and exited cleanly at Turn 56—lifting rubric points from `120.0` (`AB3b-FTVM`) to **`134.0/208.0`** (`+14.0` pts) at `2.3x` lower cost than `CTRL-FTVM`.

---

## 3. Controlled Ablations, 17-Task Dev Coverage & Cross-Model Transfer

![Matched Controls and Intervention Increments](figures/fig1_matched_ablations.png)

**Matched Unmodified Controls (`n=5`, `deepseek-v4p1-flash`).** Pairing STRAP against `all flags=0` controls on identical tasks across all three grading modes (`Fig. 1A`) lifts mean score from **`0.0000` (`0/5` passing) to `0.2664` (`4/5` non-zero, `+0.2664`)**: `fire-test-validation-memo` (`0.0000 -> 0.6442`), `roof-deck-design` (`0.0000 -> 0.2667`), `cooling-water-flush-plan` (`0.0000 -> 0.2444`), `eor-review-corrections` (`0.0000 -> 0.1769`), and `data-center-site-model` (`0.0000 -> 0.0000`, where `AB3-DCSM` eliminated `file:no_buildings` and passed `1_schema` on a 7-building IFC before failing `2_geometry` on three overlaps). Single-mechanism ablations (`Fig. 1B`) further isolate `CONVERGENCE_GUARD` v1->v2 (`wind-diaphragm-shear` `0.0000 -> 0.1492`; `fire-test-validation-memo` `0.0000 -> 0.5769`; `roof-deck-design` `0.2286` @ `$2.00` -> `0.2667` @ `$0.78`) and `EXIT_AUDIT + VISION_READ` (`0.5769 -> 0.6442`). Across all `18` runs at `5e1df45`, `EXIT_INVENTORY` executed cleanly in `0.3–0.5s` per trigger (`PA-D26` `0.1869`, `P4b-QWEN-FTVM` `0.6442`, `AB5b-LCS` `0.2514` at 80t confirming `wire_schedule.csv`, `AB5b-MEP` `0.0000` at 80t noting `solution.py` syntax-ok prior to runtime `TypeError`).

![17-Task Dev Breakdown and 3-Family Transfer](figures/fig4_failure_breakdown.png)

**Complete `17/17` Single-Container Dev Coverage (`Fig. 4A`).** Across every single-container task in `/tmp/ple/eval/dev_set.yaml` (DeepSeek at 60–80t, plus `AB5b-MEP` on `glm-5p3-flash` at 80t), STRAP achieves **`11/17` (`64.7%`) non-zero submissions** and **mean `0.2069`** (`0.2055` using `AB5b-LCS` `0.2514` at 80t; **`0.4909`** across the 5-task Phase 3–5 stratified slice `P3-LSR`, `AB5-FTVM`, `P3-FEM`, `AB5-LCS`, `AB3b-WDS`):
- **Civil (`3/4` > 0):** `landscape-sheet-revision` **`0.9481`**, `frame-extension-method` **`0.4391`**, `AB3-DCSM` `0.0000` (`2_geometry FAIL`), `foundation-strategy` `0.0000` (`ERR_NO_SUBMISSION`).
- **Mechanical (`2/5` > 0):** `fire-test-validation-memo` **`0.6442`**, `cooling-water-flush-plan` **`0.2444`**, `AB5b-MEP` `0.0000` (`ERR_EXEC`), `data-hall-mep-routing-offset` `0.0000` (`ERR_EXEC`), `heat-rejection-life-cycle-cost` `0.0000` (`ERR_NO_SUBMISSION`).
- **Electrical (`3/4` > 0):** `lv-cable-sizing` **`0.2738`**, `division-26-specifications` **`0.1869`**, `data-hall-device-takeoff` **`0.0348`**, `mv-conveyance-study` `0.0000` (`ERR_NO_SUBMISSION`).
- **Structural (`3/4` > 0):** `roof-deck-design` **`0.2667`**, `eor-review-corrections` **`0.1769`**, `seismic-diaphragm-shear` **`0.1529`**, `wind-diaphragm-shear` **`0.1492`**.

Six remaining zeros divide cleanly into `3` `ERR_NO_SUBMISSION` (unbuilt optimization scripts at T60), `2` `ERR_EXEC` (parametric `solution.py` `TypeError`s in IFC generation), and `1` `2_geometry FAIL` (IFC overlaps).

**3-Family Generalizability (`Fig. 4B`).** Without model-specific code paths, `qwen4-max` (`50t`) matched DeepSeek on `fire-test-validation-memo` (**`0.6442`** in `16t`, `$0.2475+$0.02j`) and **outscored DeepSeek** on `cooling-water-flush-plan` (**`0.3389`** vs `0.2444`) and `lv-cable-sizing` (**`0.2842`** vs `0.2738`), while `glm-5p3-flash` passed `landscape-sheet-revision` (**`0.7532`** in `26t`, `$0.0605+$0.02j`) and `frame-extension-method` (**`0.3441`**, `31/31` valid items) cleanly, confirming `COT_DISCIPLINE` and `EXIT_AUDIT` transfer across three distinct weight families (`glm-5p3-flash` struggled to package `cooling-water-flush-plan`, `eor-review-corrections`, `lv-cable-sizing`, and `wind-diaphragm-shear` within 60 turns).

---

## 4. Cost-Score Pareto Frontier & Prompt Prefix Caching

![Cost vs Score Pareto Frontier and KV-Cache Stability](figures/fig3_cost_and_cache.png)

Appending turns without mutating `SYSTEM` preserves KV prefixes across all `44` runs (`Fig. 3B`): `93.5%` cache hit rate on `AB5-FTVM` (`56t`), `94.1%` on `PA-CWF` (`59t`), and `89.3%` on `P4b-QWEN-PA1` (`50t`), with transient drops strictly confined to single `compact()` events—whereas `CTRL-FTVM` fell into every-2-turn compaction oscillations (`87.2%` cache, `$0.6246`, `0.0000`). On the Cost-Score Pareto frontier (`Fig. 3A`), `P4-GLM-LSR` (`$0.0805`, `0.7532`) and `P3-LSR` (`$0.3005`, `0.9481`) anchor the global non-dominated frontier; `AB5-FTVM` (`$0.2665`, `0.6442`) and `P4b-QWEN-FTVM` (`$0.2675`, `0.6442`) deliver `2.3x` cost reduction over `CTRL-FTVM` (`$0.6246`, `0.0000`), and `AB3b-RDD` cuts `AB2-RDD` cost `2.6x` (`$1.9978 -> $0.7750`) while improving score (`0.2286 -> 0.2667`). Total Stage-1 Fireworks spend is **`$17.3494`** (`$1.4920` Session 1, `$0.1230` overhead, `$15.4944` agent tokens, `$0.2400` judge estimates; `$6.2563` for the `18`-run `5e1df45` wave).

---

## 5. Stage-2 Wire Safety & Honest Limitations

[`submission.yaml`](../../submission.yaml) remains pinned to `google-cloud/claude-opus-5-5` (`egress: none`). Offline `litellm==1.90.0` verification confirmed both Stage-2 targets cleanly: `AnthropicConfig` (`drop_params=False`) preserves `CACHE_MARK` (`content[-1]` on merged `[tool_result, image, text]` turns) and `EFFORT="max"`, while `VertexGeminiConfig` + `_transform_request_body` (`drop_params=True`) maps `google-cloud/gemini-4-neon` (`EFFORT="high"` matching `effort_default`) cleanly with `drop_images()` catching potential Gemini role-alternation 400 errors. Disposable `kit validate` passed for both models; live GCP Vertex `kit check` remains pending GCP credentials.

**Limitations:** (1) `12/29` World/MCP dev tasks require multi-container `docker-compose` networking blocked on this DevBox kernel (`CONFIG_NFT_REDIR` absent); (2) frontier Stage-2 models (`claude-opus-5-5` / `gemini-4-neon`) will start with higher unmodified baselines than flash dev models, compressing raw `+26.64 pt` gains; (3) `6/17` single-container tasks still scored `0.0000` from IFC runtime/geometry errors or unpacking at 60 turns. Nevertheless, six lightweight, domain-agnostic safeguards reliably turn silent CoT spirals and blind exits into verified multi-format engineering deliverables across models.
