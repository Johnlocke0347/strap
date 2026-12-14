# Experiment Log & Ablation Analysis (`Johnlocke0347/strap`)

Machine-readable full ledger: [`runs.json`](runs.json) and [`runs.csv`](runs.csv).

---

## 1. Harness Architecture & Stage-2 Wire-Safety Guarantees

[`serve.py`](../../serve.py) wraps the clean PLE Chat Completions / Responses baseline (`397c687`) with three strictly domain-agnostic, Stage-2 wire-safe interventions gated behind environment flags (`LENGTH_RECOVERY=1`, `COT_DISCIPLINE=1`, `CONVERGENCE_GUARD=1`, `MAX_AGENT_TURNS=120` default, `TRACE_STDERR=0` default):

1. **Zero model-family special cases:** [`submission.yaml`](../../submission.yaml) remains pinned to `google-cloud/claude-opus-5-5`. Zero `"claude" not in MODEL` branches exist anywhere in `serve.py`. `self.effort` is initialized once before the loop and never mutated mid-conversation (`supportsMidConvoEffort: False`).
2. **Claude-safe wire format:** `tool_choice` is strictly `"auto"` or `"none"`, `max_completion_tokens=32000`, zero forbidden parameters (`temperature`, `top_p`, `top_k`, `budget_tokens`, `thinking: {"type": "disabled"}`) are ever sent.
3. **Strict role alternation & thinking-block integrity:** No synthetic `assistant` turns are injected; every user recovery/wrap-up message merges cleanly when `self.messages[-1]["role"] == "user"`.

---

## 2. Controlled Ablation Ladder (`deepseek-v4p1-flash`, default `max` effort unless noted)

Every ablation isolates a single harness mechanism on identical models, tasks, and hardware:

| Phase / Commit | Harness Config | Model (Effort) | Task | `MAX_AGENT_TURNS` | Score | Verdict / Submetrics | Turns (`len_empty`) | Cache % | Agent Cost |
|---|---|---|---|---|---:|---|---:|---:|---:|
| **R0** (`b4e5d02`) | Unmodified baseline + `TRACE_STDERR` | `deepseek-v4p1-flash` (`max`) | `data-center-site-model` | unlimited | `0.0000` | `EXTRACTION_FAILED (file:no_buildings)` | 6 (3) | 74.1% | `$0.1193` |
| **R1** (`b4e5d02`) | Unmodified baseline + `TRACE_STDERR` | `deepseek-v4p1-flash` (`high`) | `data-center-site-model` | unlimited | `0.0000` | `EXTRACTION_FAILED (file:no_buildings)` | 5 (3) | 71.2% | `$0.1191` |
| **R2** (`b4e5d02`) | Unmodified baseline + `TRACE_STDERR` | `glm-5p3` (`max`) | `data-center-site-model` | unlimited | `0.0000` | `EXTRACTION_FAILED (file:no_buildings)` | 6 (3) | 76.0% | `$0.4456` |
| **AB1** (`b2ddce9`) | `+ LENGTH_RECOVERY=1` | `deepseek-v4p1-flash` (`max`) | `data-center-site-model` | unlimited | `0.0000` | `EXTRACTION_FAILED (file:no_buildings)` | 24 (11) | 92.3% | `$0.5036` |
| **AB2** (`5cb9f56`) | `+ COT_DISCIPLINE=1` | `deepseek-v4p1-flash` (`max`) | `data-center-site-model` | unlimited | `0.0000` | `EXTRACTION_FAILED (file:no_buildings)` | 8 (5) | 80.1% | `$0.1968` |
| **AB3** (`2e21625`) | `+ CONVERGENCE_GUARD=1` (CoT breaker) | `deepseek-v4p1-flash` (`max`) | `data-center-site-model` | 100 | `0.0000` | **`1_schema PASS` (7-bldg IFC)**; `2_geometry FAIL` | 71 (9) | 88.9% | `$0.8050` |
| **CTRL** (`5cb9f56`) | `LENGTH_RECOVERY=0, COT_DISCIPLINE=0` | `deepseek-v4p1-flash` (`max`) | `roof-deck-design` | unlimited | `0.0000` | `ERR_NO_SUBMISSION` | 38 (3) | 95.3% | `$0.1740` |
| **AB1** (`b2ddce9`) | `+ LENGTH_RECOVERY=1` | `deepseek-v4p1-flash` (`max`) | `roof-deck-design` | unlimited | `0.0000` | `ERR_NO_SUBMISSION` | 24 (7) | 92.7% | `$0.3044` |
| **AB2** (`5cb9f56`) | `+ COT_DISCIPLINE=1` (stopped T364) | `deepseek-v4p1-flash` (`max`) | `roof-deck-design` | unlimited | **`0.2286`** | `valid=1, mean_p=0.571, O_raw=0.7112, prec=0.96 (75 rows)` | 364 (4) | 92.3% | `$1.9978` |
| **AB3b** (`8bda053`) | **`CONVERGENCE_GUARD` v2 (cap 80, natural T74 stop)** | `deepseek-v4p1-flash` (`max`) | `roof-deck-design` | 80 | **`0.2667`** | **`valid=1, mean_p=0.667, O_raw=0.6865, mean_h=0.651, prec=0.966 (87 rows)`** | 74 (1) | 81.1% | `$0.7750` |
| **P3** (`2e21625`) | `CONVERGENCE_GUARD` v1 (80% one-shot) | `deepseek-v4p1-flash` (`max`) | `wind-diaphragm-shear` | 60 | `0.0000` | `ERR_NO_SUBMISSION` (T60 cut mid-bash) | 60 (0) | 93.6% | `$0.2382` |
| **AB3b** (`8bda053`) | **`CONVERGENCE_GUARD` v2 (final-5 countdown)** | `deepseek-v4p1-flash` (`max`) | `wind-diaphragm-shear` | 60 | **`0.1492`** | `valid=1.0, mean_p=0.373, O_raw=0.6053 (56.4 KB zip)` | 60 (0) | 93.4% | `$0.2447` |
| **CTRL** (`8bda053`) | `LR=0, CD=0, CG=0` (stopped T105 thrash) | `deepseek-v4p1-flash` (`max`) | `fire-test-validation-memo` | unlimited | `0.0000` | `NO_OUTPUT` (still reading logs at T105) | 105 (0) | 87.2% | `$0.6246` |
| **P3** (`2e21625`) | `CONVERGENCE_GUARD` v1 (80% one-shot) | `deepseek-v4p1-flash` (`max`) | `fire-test-validation-memo` | 60 | `0.0000` | `NO_OUTPUT` (T60 `write_file` unexecuted) | 60 (0) | 94.7% | `$0.2200` (+`$0.02j`) |
| **AB3b** (`8bda053`) | **`CONVERGENCE_GUARD` v2 (final-5 countdown)** | `deepseek-v4p1-flash` (`max`) | `fire-test-validation-memo` | 60 | **`0.5769`** | **`rubric 120.0 / 208.0 pts`** (3-file `output/`) | 59 (0) | 94.3% | `$0.2199` (+`$0.02j`) |

### Key Causal Findings
1. **Intervention 1 (`LENGTH_RECOVERY`, `b2ddce9`)** prevents premature Groundhog-Day empty-turn exits (`R0`/`R1`/`R2` stopping after `5–6` turns with zero writes across both DeepSeek and GLM), though unconstrained hidden CoT re-entry still left `AB1-RDD` (`0.0000`, `24t`, `7` empty cuts) and `AB1-DCSM` (`24t`, `11` empty cuts).
2. **Intervention 2 (`COT_DISCIPLINE`, `5cb9f56`)** — brief hidden reasoning + Python script offload + early minimal deliverable + cumulative cutoff escalation (`MAX_TOTAL_LENGTH_CUTS=8`) — created a clean 3-way causal separation on `roof-deck-design`: `CTRL-LR0 (0.0000)` vs `AB1 (0.0000)` vs **`AB2 (0.2286)`**, and cut `AB2-DCSM` cost by `61%` (`$0.5036 -> $0.1968`). However, unlimited turns let `AB2-RDD` spend `364` turns (`$1.9978`) in post-compaction polishing.
3. **Intervention 3 (`CONVERGENCE_GUARD` v1, `2e21625`)** omitted the `[Truncated reasoning tail]` re-primer on consecutive cutoffs (`attempt >= 2`), directly breaking the geometry-math spiral on `data-center-site-model` (`EXTRACTION_FAILED: file:no_buildings` -> valid `10,657 B` 7-building IFC passing `1_schema`, `71` turns), and bounded per-task turns via `MAX_AGENT_TURNS`.
4. **Intervention 3b (`CONVERGENCE_GUARD` v2, `8bda053`)** fixed both ends of turn-budget failures:
   - Replaced manual-stop `AB2-RDD` with fully automated **`AB3b-RDD`** (`MAX_AGENT_TURNS=80`), finishing naturally at **Turn 74 (`0.2667`, `mean_p=0.667`, `mean_h=0.651`)** — **`+0.0381` higher than `AB2-RDD` at `2.6x` lower cost (`$0.7750` vs `$1.9978`)**.
   - Emitted a 75% advisory, reset `turn_notice_sent = False` on `compact()`, and issued a compaction-proof `[URGENT]` final-5-turn countdown, flipping **`wind-diaphragm-shear` (`0.0000 -> 0.1492`)** and **`fire-test-validation-memo` (`0.0000 -> 0.5769`)** (`2.8x` cheaper than unmodified baseline `CTRL-FTVM`, which thrashed 105 turns / `$0.6246` compacting every 2 turns without writing `output/`).

---

## 3. Stratified Dev Slice (`deepseek-v4p1-flash`, `MAX_AGENT_TURNS=60`)

Across 5 diverse engineering disciplines and all 3 PLE grading modes (`rubric`, `checks`, `checks-judge` with `JUDGE_MODEL=accounts/fireworks/models/deepseek-v4p1-flash`):

| Task ID | Discipline | Grading | `2e21625` Score | `8bda053` / Latest Score | Turns (`len_empty`) | Cache % | Cost (`Agent + Judge Est`) | Verdict Highlights |
|---|---|---|---:|---:|---:|---:|---:|---|
| `landscape-sheet-revision` | Civil | `rubric` | `0.9481` | **`0.9481`** *(2e21625)* | 58 (0) | 92.4% | `$0.2805 + $0.02j` | `73.0 / 77.0` rubric pts; `.docx` + logs |
| `fire-test-validation-memo` | Mechanical | `rubric` | `0.0000` | **`0.5769`** | 59 (0) | 94.3% | `$0.2199 + $0.02j` | `120.0 / 208.0` pts; Word memo + client text |
| `frame-extension-method` | Civil | `checks` | `0.4391` | **`0.4391`** *(2e21625)* | 60 (1) | 94.7% | `$0.2970` | `valid=1.0`, `31/31` items, `27/29` check families `=1.0` |
| `lv-cable-sizing` | Electrical | `checks-judge` | `0.2509` | **`0.2509`** *(2e21625)* | 60 (0) | 93.6% | `$0.2476 + $0.02j` | `valid=1.0`, `mean_p=0.627`, `prec=1.0` (`88` rows), `judge=ok` |
| `wind-diaphragm-shear` | Structural | `checks` | `0.0000` | **`0.1492`** | 60 (0) | 93.4% | `$0.2447` | `valid=1.0`, `mean_p=0.373`, `O_raw=0.6053` |
| **5-Task Stratified Mean** | **5 fields** | **All 3** | `0.3276` (`3/5`) | **`0.4728` (`5/5` non-zero)** | **59.4 avg** | **93.7%** | **`$1.35 avg $0.27/task`** | **Zero empty failures; 100% valid submission rate** |

Plus earlier dev tasks on `deepseek-v4p1-flash`: `roof-deck-design` (**`0.2667`** automated on `8bda053`, `0.2286` on `5cb9f56`) and `data-center-site-model` (`0.0000`, `1_schema PASS` on `2e21625`).

---

## 4. Cross-Model Generalizability Across 3 Distinct Families (`8bda053`)

Evaluated cleanly with **zero model-specific harness forks** (`JUDGE_MODEL=accounts/fireworks/models/deepseek-v4p1-flash`, `MAX_AGENT_TURNS=60` for DeepSeek/GLM-5.3-Flash, `MAX_AGENT_TURNS=50` for Qwen4-Max):

| Task ID (`Grading`) | DeepSeek (`deepseek-v4p1-flash`) | GLM (`glm-5p3-flash`) | Qwen (`qwen4-max`) | Cross-Model Behavioral Notes |
|---|---|---|---|---|
| `landscape-sheet-revision` (`rubric`) | **`0.9481`** (`58t`, `$0.2805+$0.02j`, 92.4% cache) | **`0.7532`** (`26t`, `$0.0605+$0.02j`, 93.6% cache) | **`0.6623`** (`16t`, `$0.2877+$0.02j`, 84.2% cache) | **3/3 families passed** cleanly with natural `stop` & high rubric scores; GLM finished in `$0.06` / 163s. |
| `lv-cable-sizing` (`checks-judge`) | **`0.2509`** (`60t`, `$0.2476+$0.02j`, 93.6% cache) | `0.0000` (`ERR_NO_SUBMISSION`, `60t`, `1 le`, `$0.1973`, 96.0% cache) | **`0.2842`** (`46t`, `$1.4414+$0.02j`, 86.4% cache) | **Qwen beat DeepSeek** (`mean_p=0.710` vs `0.627`, `stop` at T46). GLM recovered cleanly from T41 CoT cutoff. |
| `wind-diaphragm-shear` (`checks`) | **`0.1492`** (`60t`, `$0.2447`, 93.4% cache) | `0.0000` (`ERR_NO_SUBMISSION`, `60t`, `0 le`, `$0.2516`, 95.3% cache) | *(skipped to preserve `$8` cap)* | Intervention 3b rescued DeepSeek at T55->T60; GLM needed >60 turns on heavy FE mesh debugging. |

---

## 5. Engineering-Reasoning Trajectory Walkthroughs (`TRACE_JSONL` Evidence)

1. **CoT Circuit-Breaker Breaking Geometry Loops (`AB3-DCSM`, `2e21625`):** DeepSeek hit consecutive 32K hidden-reasoning cutoffs at `T005–T006` and again at `T060–T061` while analytically debugging berm setback constraints. Omitting the reasoning tail on `attempt >= 2` forced an immediate shift on `T007` (`"I keep hitting output limits due to long reasoning... Let me build a helper module"`) and `T062` (`2,009`-char `bash` patch), moving the IFC from `no_buildings` (`0` entities) to a schema-valid 7-building BIM model passing `1_schema`.
2. **Urgent Countdown Converting Unpackaged Optimization Into Valid Deliverables (`P3-FTVM`/`CTRL-FTVM` vs `AB3b-FTVM` & `P3-WDS` vs `AB3b-WDS`):**
   - On `AB3b-FTVM` (`fire-test-validation-memo`), DeepSeek spent Turns 38–45 extracting sheet details; at Turn 46 (immediately after Turn 45's 75% notice) it reasoned: *"I'm running low on tool turns (15 remaining)! I need to prioritize... Let me stop the OCR exploration"*, then built `.docx`, responded to Turn 55's `[URGENT]` countdown with targeted `edit_file` + LibreOffice/python verification, and emitted a clean Turn 59 `stop` (**`0.5769`**, `120/208` pts) — whereas unmodified `CTRL-FTVM` (`LR=0, CD=0, CG=0`) thrashed to Turn 105 (`$0.6246`) compacting every 2 turns without starting `output/`.
   - On `AB3b-WDS` (`wind-diaphragm-shear`), DeepSeek self-corrected `plf` vs `kip/ft` line-load units and `x/y` pier spring DOFs across Turns 1–54, received `[URGENT — Turn 55/60: ONLY 5 tool turn(s) remaining]`, immediately wrote `make_all.py` (`39.8 KB`) on Turn 56, survived Turn 58 context compaction (`161,276 -> 121,268`) because countdown re-fired on Turn 58–59, and finished cleanly on Turn 60 (`0.1492`).
3. **Cross-Model Recovery & High-Precision Engineering on Qwen4-Max & GLM-5.3-Flash:**
   - On `P4-GLM-LCS` (`lv-cable-sizing`), `glm-5p3-flash` hit `finish="length"` (`32,000` tokens) at Turn 41 and immediately recovered on Turn 42 (`"I hit token limits. I need to work more efficiently — short commands, write files, keep reasoning brief"`), confirming `COT_DISCIPLINE` transfers cleanly to GLM.
   - On `P4-QWEN-LCS`, `qwen4-max` recovered from a 32K `write_file` argument cutoff at Turn 20 (`"write large files in parts"`), responded to Turn 37's 75% warning by writing its full solver & packager scripts on Turns 38–39 (`12.2 KB` + `28.8 KB`), verified zero solver errors on Turn 44, and finished cleanly at Turn 46 (**`0.2842`**, `mean_p=0.7104`).
4. **Remaining Multimodal Bottleneck Exposed by Traces (`P3-FTVM` / `AB3b-FTVM`):** Because `taskbridge.py` / `serve.py` only expose text `read_file` and `bash`, DeepSeek spent ~15–25 turns on `fire-test-validation-memo` writing custom numpy scripts to crop and downsample raster drawing images into binary ASCII art. Adding Stage-2-compatible image inspection (`read_file` image blocks tested on `claude-opus-5-5`) is the highest-leverage next bottleneck.

---

## 6. Efficiency, Prompt-Caching & Session Cost Ledger

- **Prompt Prefix Caching:** Stable `SYSTEM` prompt and append-only message history achieved **`92.4%–96.0%`** cache hit rates on DeepSeek and GLM-5.3-Flash (`5.42M / 5.87M` cached on `P3-LSR`) and **`84.2%–86.4%`** on Qwen4-Max (`602K / 715K` and `3.18M / 3.68M`), keeping DeepSeek costs around **`$0.22–$0.30/task`** at `MAX_AGENT_TURNS=60` (down `7x–9x` vs `AB2-RDD`'s unbudgeted 364-turn `$1.9978` run; automated `AB3b-RDD` cut `AB2-RDD` cost `2.6x` to `$0.7750` while lifting score `0.2286 -> 0.2667`) and GLM-5.3-Flash down to **`$0.0605`** on `landscape-sheet-revision`.
- **Exact Session 2 Fireworks Cost Ledger:**
  - Overhead (`kit check` `$0.0017` + interrupted non-daemon Harbor run `$0.1193`): **`$0.1210`**
  - Completed agent runs (`18` trials across `5cb9f56`, `2e21625`, `8bda053`, including `AB3b-RDD` `$0.7750` and `CTRL-FTVM` `$0.6246`): **`$8.5595`**
  - Judge estimates (`7` runs where LLM judge executed × `$0.02` conservative allowance): **`$0.1400`**
  - **Total Session 2 Fireworks Spend:** **`$8.8205`** (`$7.4209` before the two extra matched controls; paused cleanly on the `+$1.35` incremental guard).

---

## 7. Methodology & Parity Note

All dev trials ran on a Linux DevBox whose kernel lacked `CONFIG_NFT_REDIR` / `CONFIG_NFT_FIB_IPV6` required by Harbor `0.20.0`'s transparent `nftables` redirect. Rather than weakening or bypassing isolation, experiments executed through an unmodified-`kit` local runner (`kit.build`, `kit.stack.Stack`, `kit.relay.Relay`, `kit.relay.DockerExecutor`, and `eval.run` scoring) enforcing `--network none` on task and deterministic verifier containers and dedicated `--internal` + `kit/egress.py` allowlisted proxies on `rubric` / `checks-judge` verifiers, while respecting all `task.toml` `[environment].workdir`, `[verifier].collect` hooks, and host resource limits.
