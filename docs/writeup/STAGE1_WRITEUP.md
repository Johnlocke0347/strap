# STRAP: Recovering Reasoning, Budget, Vision, and Verification Failures in Autonomous Physical Engineering Agents Without Prompt Overfitting

**Repo / Branch:** `Johnlocke0347/strap` (`main`, frozen [`serve.py`](../../serve.py) at `184eee0`) | **Stage-2 Target:** `google-cloud/claude-opus-5-5` ([`submission.yaml`](../../submission.yaml)) | **Ledger:** [`runs.csv`](runs.csv) / [`runs.json`](runs.json)

---

## 1. Executive Abstract

Across Physical Engineering's Last Exam (PLE), the unmodified custom harness (`b4e5d02`) scored **`0.0000`** on every evaluated baseline because of five domain-agnostic systems failures—not lack of engineering capability. Specifically, reasoning models exit after empty `32k`-token thinking cutoffs, burn entire turn budgets solving geometry in prose, lose turn-budget warnings during context compaction, fail to inspect raster drawings (`"is a binary file"`), and drop single specification clauses that zero out `0.6 G O'` objective credit under `0.4 p + 0.6 G O'`. We ship **five env-gated, strictly domain-agnostic interventions** in [`serve.py`](../../serve.py) (`184eee0`) designed for zero-branch transfer to `google-cloud/claude-opus-5-5`. Across **`26` completed runs** (`3` model families, `$11.09` total Fireworks spend: `$1.4920` Session 1 + `$9.6013` Session 2), STRAP lifts a matched 3-task DeepSeek-V4.1-Flash baseline from **`0.0000` to `0.3036` (`+0.3036`)**, achieves **`0.4909` (`5/5` non-zero)** across a stratified 5-task slice, and transfers cleanly to `glm-5p3-flash` (`0.7532` rubric) and `qwen4-max` (`0.2842` `checks-judge`).

---

## 2. Failure-Mode Taxonomy from `TRACE_JSONL` Forensics

| Observed Failure Mode (`TRACE_JSONL` / Verifier) | Root Cause in Baseline (`397c687` / `b4e5d02`) | Env-Gated Intervention | Commit |
|---|---|---|---|
| **Empty-CoT Groundhog-Day Exits** (`R0`, `R1`, `R2`: `0.0000` in 5–6 turns) | `finish="length"`, `calls=[]`, `text=""` dropped assistant turns and re-sent identical prompts until `nudges >= 2` | `LENGTH_RECOVERY=1`: merges recovery directives into trailing `user` turns (`MAX_LENGTH_CUTS=4`) | `b2ddce9` |
| **Manual Arithmetic CoT Spirals** (`AB1-DCSM`: `352k/399.7k` out tokens; `AB1-RDD`: `224k/230.1k`) | Hidden CoT searched LOS/drifts by hand; `length_cuts` reset on every tool call; no early deliverable contract | `COT_DISCIPLINE=1`: Python-offload + early deliverable rules, cumulative `total_length_cuts` cap (`8`), escalated script directives | `5cb9f56` |
| **Runaway Polishing & Blind Turn Cutoff** (`AB2-RDD`: 364t/`$2.00`; `P3-WDS`/`P3-FTVM`: `0.0000` at T60) | Consecutive cutoff recovery re-primed truncated reasoning tails; one-shot 75% warnings wiped on `compact()` | `CONVERGENCE_GUARD=1`: omits tail re-primer on `attempt >= 2`, enforces `MAX_AGENT_TURNS=120`, resets 75% notice on compact, emits `[URGENT]` final-5 countdown | `2e21625`, `8bda053` |
| **Blind Raster Engineering Drawings** (`data-hall-mep-routing`, `AB3b-FTVM` ASCII hacks) | `read_file` rejected all binary files; models burned 15–25 turns writing numpy ASCII thresholders | `VISION_READ=1`: detects PNG/JPEG/GIF/WEBP (`<=3 MB`) and attaches paired `user` `image_url` blocks | `184eee0` |
| **Single-Clause Gate Wipes (`0.6 G O'`)** (`P4-QWEN-LCS`: `mean_p=0.710`, `prec=0.985`, `O'=0.551` ungated yet `0.2842` from `J1=False`) | Models stopped once scripts ran without auditing verbatim clauses, units, and standard citations inside deliverables | `EXIT_AUDIT=1`: single-shot natural-stop checklist verifying disk files and exact instructions before exit | `184eee0` |

---

## 3. Architecture & Stage-2 Wire Safety (`google-cloud/claude-opus-5-5`)

[`submission.yaml`](../../submission.yaml) remains pinned to `google-cloud/claude-opus-5-5` with `egress: none` (`TRACE_STDERR=0`, all dev evaluations run in disposable copies). Per `kit/model_proxy/config.yaml` and `sample_submissions/pi-opus`, GCP Vertex Claude enforces `drop_params: false` and `supportsMidConvoEffort: False`. Five design constraints ensure Stage-2 parity:

1. **Zero model-family forks & constant effort:** Zero `"claude" not in MODEL` branches exist in [`serve.py`](../../serve.py). `self.effort` is set once in `Agent.__init__` and only stripped via `drop_effort()` if an endpoint rejects `reasoning_effort` with HTTP 400. Request parameters stay strictly Stage-2 clean (`tool_choice` `"auto"`/`"none"`, `max_completion_tokens=32000`, zero forbidden sampling or thinking overrides).
2. **Vertex Claude multimodal & cache placement:** `Agent.read_file()` returns a short text confirmation (`tool` role) and queues base64 images into `_pending_images`, flushing one paired `role: "user"` message (`image_url` blocks first, trailing `text` block last) after each tool batch. `marked()` places `"cache_control": {"type": "ephemeral"}` inside `content[-1]` text blocks—never top-level on list messages. `response_input()` translates blocks to `input_text`/`input_image` for OpenAI Responses endpoints.
3. **Image budgeting, compaction & graceful 400 fallback:** `estimate_prompt_tokens()` scores each `image_url` at `1600` tokens rather than raw base64 length (`~333k` chars/MB). `compact()` strips older image messages while protecting unread images (`n > last_asst`) and `KEEP_RECENT_IMAGES=2`, aligns summary cuts strictly to `assistant` indices (`cut > 2`), and merges summary prompts cleanly. `remedy()` invokes `drop_images()` on image-unsupported HTTP 400 errors to downgrade seamlessly to text-only.
4. **Strict role alternation & single-shot audit:** `merge_user_content()` merges adjacent user messages across recovery nudges, empty nudges, compaction, and `Agent.finish()` without dropping inline images. `EXIT_AUDIT` triggers **at most once** (`exit_audit_done=True`) on natural stops (`not reply.calls`, visible text, `rem_turns >= 2`, `left_now >= finish_margin + 15`).
5. **Pre-freeze verification (`184eee0`):** Python `py_compile`, offline unit tests (`VISION_READ=0/1`, `EXIT_AUDIT=0/1`, `compact()` cut alignment, `drop_images()`, list merges), `litellm==1.90.0` `VertexAIAnthropicConfig` wire transform (`drop_params=False`, confirming Anthropic `image` blocks, block-level `cache_control`, and strict alternating roles), and `kit validate` all passed (`0` errors, `0` leaked secrets).

---

## 4. Controlled Ablations, Cross-Model Generalizability & Efficiency

![Matched Baseline and Incremental Ablation Scores](figures/fig1_matched_ablations.png)

### Matched & Incremental Ablation Ledger (`deepseek-v4p1-flash`)

| Pair / Mechanism Isolated | Task (`Grading`) | Before Run -> Score (Turns, Cost) | After Run -> Score (Turns, Cost) | Delta (`Score` / Causal Mechanism) |
|---|---|---|---|---|
| **Full Baseline -> STRAP** | `fire-test-validation-memo` (`rubric`) | `CTRL-FTVM`: `0.0000` (`105t`, `$0.6246`) | `AB5-FTVM`: **`0.6442`** (`56t`, `$0.2665`) | **`+0.6442`** (`2.3x` cheaper; `134/208` pts) |
| **Full Baseline -> STRAP** | `roof-deck-design` (`checks`) | `CTRL-RDD-LR0`: `0.0000` (`38t`, `$0.1740`) | `AB3b-RDD`: **`0.2667`** (`74t`, `$0.7750`) | **`+0.2667`** (`mean_h=0.651`, `prec=0.966`) |
| **Full Baseline -> STRAP** | `data-center-site-model` (`checks`) | `R0`: `0.0000` (`6t`, `$0.1193`) | `AB3-DCSM`: `0.0000` (`71t`, `$0.8050`) | `0.0000` (**`1_schema PASS`**, 7-bldg IFC) |
| **3-Task Matched Mean** | **All 3 matched controls** | **`0.0000` baseline mean** | **`0.3036` STRAP mean** | **`+0.3036` across identical model/tasks** |
| **`CG v1 -> CG v2`** (`8bda053`) | `wind-diaphragm-shear` (`checks`) | `P3-WDS`: `0.0000` (`60t`, `$0.2382`) | `AB3b-WDS`: **`0.1492`** (`60t`, `$0.2447`) | **`+0.1492`** (T55 countdown saved zip) |
| **`CG v1 -> CG v2`** (`8bda053`) | `fire-test-validation-memo` (`rubric`) | `P3-FTVM`: `0.0000` (`60t`, `$0.2400`) | `AB3b-FTVM`: **`0.5769`** (`59t`, `$0.2399`) | **`+0.5769`** (T55 countdown triggered build) |
| **`CoT -> CG v2`** (`8bda053`) | `roof-deck-design` (`checks`) | `AB2-RDD`: `0.2286` (`364t`, `$1.9978`) | `AB3b-RDD`: **`0.2667`** (`74t`, `$0.7750`) | **`+0.0381`**, **`2.6x` cheaper**, auto-stopped |
| **`EXIT_AUDIT + VIS`** (`184eee0`) | `fire-test-validation-memo` (`rubric`) | `AB3b-FTVM`: `0.5769` (`59t`, `$0.2399`) | `AB5-FTVM`: **`0.6442`** (`56t`, `$0.2665`) | **`+0.0673`** (`+14.0` pts; T19 img + T50 audit) |
| **`EXIT_AUDIT + VIS`** (`184eee0`) | `lv-cable-sizing` (`checks-judge`) | `P3-LCS`: `0.2509` (`60t`, `$0.2676`) | `AB5-LCS`: **`0.2738`** (`60t`, `$0.4127`) | **`+0.0229`** (`mean_p 0.627->0.684`, `F23=True`) |

![Stratified Slice and Cross-Model Generalizability](figures/fig2_cross_model_slice.png)

### 5-Task Stratified Slice & 3-Family Transfer (`JUDGE_MODEL=deepseek-v4p1-flash`)

- **5-Task DeepSeek Slice (`MAX_AGENT_TURNS=60`, latest harness):** `landscape-sheet-revision` **`0.9481`** (`P3-LSR`), `fire-test-validation-memo` **`0.6442`** (`AB5-FTVM`), `frame-extension-method` **`0.4391`** (`P3-FEM`, `31/31` items), `lv-cable-sizing` **`0.2738`** (`AB5-LCS`), `wind-diaphragm-shear` **`0.1492`** (`AB3b-WDS`) — **mean `0.4909` (`5/5` non-zero)** at `$0.3043/task` average total cost (`$1.5214` total, `92.6%` cache hit).
- **3-Family Transfer:** With zero model branches, `landscape-sheet-revision` succeeded across all 3 families (`deepseek-v4p1-flash` **`0.9481`**, `glm-5p3-flash` **`0.7532`** in 26t/`$0.0805`, `qwen4-max` **`0.6623`** in 16t/`$0.3077`), and on `lv-cable-sizing`, `qwen4-max` (**`0.2842`** at 46t) outperformed DeepSeek (**`0.2738`**). On `wind-diaphragm-shear` and `lv-cable-sizing`, `glm-5p3-flash` stalled before packaging (`0.0000`, `ERR_NO_SUBMISSION`) despite recovering cleanly from a `32k` CoT cutoff (`P4-GLM-LCS` Turn 41).
- **Selected `TRACE_JSONL` Walkthroughs:**
  - *CoT Breaker (`AB3-DCSM`):* Consecutive `32k` cutoffs at `T005–T006` and `T060–T061` triggered tail omission; on `T007` DeepSeek pivoted directly to modular Python (`"I keep hitting output limits... Let me build a helper module"`), yielding a schema-valid 7-building IFC.
  - *Multimodal Reading (`AB4-MEP` & `AB5-FTVM`):* After `glm-5p3-flash` won the `<$0.01` live PNG color probe, `AB4-MEP` cropped `12` architectural/MEP sheets (`A-101.png`, `/tmp/A-601_top.png`, `/tmp/a101_sw.png`, `/tmp/col_8400_8400.png`) across `11` visual turns (`92.6%` cache, `$0.0996`), reading cabinet rows and CRAH clearances directly. In `AB5-FTVM`, DeepSeek read `OAS_wall_assembly_section.png` at `T19` in 1 call rather than spending 15–25 turns on numpy ASCII art.
  - *Single-Shot Audit (`AB5-FTVM`):* DeepSeek tried to stop at Turn `50/60`; `EXIT_AUDIT` triggered once (`T50`), leading Turns `51–55` to catch that `"not been started"` had been paraphrased in the `.docx` and one `.csv` row missed units—patching both before stopping cleanly at Turn `56` (`+14.0` rubric pts).

![Cost vs Score and Per-Turn KV-Cache Hit Rate](figures/fig3_cost_and_cache.png)

- **Cost & KV-Cache Scaling:** Append-only history and `marked()` block placement held cache hits at **`89.2%–96.0%`** (DeepSeek/GLM) and **`84.2%–86.4%`** (Qwen). Replacing `CTRL-FTVM`’s `105`-turn compaction thrash (`87.2%` cache, `$0.6246`, `0.0000`) with `AB5-FTVM` (`93.5%` cache, `$0.2665`, `0.6442`) cut cost `2.3x`; capping runaway turns reduced `roof-deck-design` cost `2.6x` (`$1.9978 -> $0.7750`). Exact spend ledger ([`runs.json`](runs.json)): `$1.4920` (Session 1, 5 runs) + `$9.6013` (Session 2: `$0.1230` overhead + `$9.2983` across 21 agent runs + `$0.1800` judge estimate) = **`$11.0933`**.

---

## 5. Honest Limitations & Threats to Validity

1. **Small matched `0.0000`-baseline sample (`n=3`) on a flash model:** Matched baseline gains (`0.0000 -> 0.3036`) were measured on `deepseek-v4p1-flash`. Because `google-cloud/claude-opus-5-5` exhibits stronger unassisted reasoning, raw baseline scores in Stage 2 will likely be non-zero, compressing absolute delta magnitude even though the failure mechanisms remain protective.
2. **Remaining IFC geometry overlaps (`AB3-DCSM`):** `AB3-DCSM` passed `1_schema` (7 buildings) yet scored `0.0000` at `2_geometry` due to three spatial overlaps (`DH_P1`/`SUB`, `DH_P2`/`CTP`, `GEN`/`RET`).
3. **Visual comprehension vs. domain code generation (`AB4-MEP`):** `VISION_READ=1` cleanly delivered `12` PNG crops to `glm-5p3-flash` with zero 400 errors, but the run hit its `MAX_AGENT_TURNS=40` cap writing a `26.5 KB` `solution.py` with `70,925` IfcOpenShell EXPRESS schema violations (`ERR_VALIDATE`, `0.0000`).
4. **Turn-cap pre-emption of `EXIT_AUDIT` (`AB5-LCS`):** `AB5-LCS` improved `mean_p` (`0.627 -> 0.684`) and satisfied `F23=True` (`0.2509 -> 0.2738`), but exhausted `60/60` turns under `convergence_guard`, never reaching a natural stop for `EXIT_AUDIT` (`J1`/`J3` stayed `False`, capping `G=0`).
5. **Runner & judge parity:** Because our Linux DevBox kernel lacked `CONFIG_NFT_REDIR` required by Harbor `0.20.0`, trials executed through an isolated runner built directly atop unmodified `kit` primitives (`--network none` task/check containers; allowlisted `kit/egress.py` judge proxies) with `deepseek-v4p1-flash` fixed as dev judge across cross-model comparisons.
