# Remote Session Handoff Guide (`Johnlocke0347/strap`)

This document gives an autonomous **Antigravity online remote session** everything needed to continue iterating on our submission for the **Physical Engineering's Last Exam (PLE)** Kaggle competition (deadline: **Jan 5, 2027**) without repeating past dead ends.

---

## 1. Mission, Rules & Repo Structure

- **Competition:** Physical Engineering's Last Exam (`google-research/ple`), 29 public dev tasks (`eval/dev_set.yaml`), graded via Harbor + isolated Docker verifiers.
- **Stage 1 qualification (Top 100):** Submit our harness repo plus a `<= 2,000`-word Writeup containing:
  1. Controlled ablations against the unmodified baseline (`397c687`).
  2. Engineering-reasoning trajectory walkthroughs (`TRACE_STDERR=1` JSONL evidence).
  3. Efficiency & cost scaling analysis.
  4. **Cross-model generalizability across `>= 2` distinct model families** on the 29 dev tasks.
- **Stage 2 target model (CRITICAL):**
  - Root `submission.yaml` **must stay pinned to `google-cloud/claude-opus-5-5`** (with Apache-2.0 `LICENSE` at root).
  - Never commit API keys, `TRACE_STDERR: "1"`, or `openai-compatible/...` dev overrides to `submission.yaml`.
  - All remote/local dev runs copy the repo to a disposable `/tmp/...` directory and override `submission.yaml` there.
- **Fair play (`docs/rules.md`):**
  - **NEVER** read, inspect, or reference `tasks/*/tests/*` (grading scripts, reference files, expected answers) in the PLE kit or `~/.cache/plebench/tasks/`.
  - **NEVER** hardcode task IDs or branch on specific tasks in `serve.py`.
  - Keep `TRACE_STDERR` **unset** in committed `submission.yaml` (`docs/rules.md:71` forbids logging test task prompts/files). Set `TRACE_STDERR: "1"` only inside disposable `/tmp/.../submission.yaml` `env:`.
- **Git branches (`Johnlocke0347/strap`):**
  - `main` (`b2ddce9` before this doc): Clean upstream `sample_submissions/custom-openai` (`397c687`) + crash-safe `TRACE_STDERR=1` JSONL logger (`b4e5d02`) + Stage-2-safe **Intervention 1** (`b2ddce9`).
  - `archive/phase1-ifc-cerebras` (`2d1ae0b`): Historical archive of failed Phase 1 Cerebras/IFC patches (useful only as "ideas that failed" context for the Stage 1 writeup; **never merge back**).

---

## 2. Hard Stage-2 Constraints (`google-cloud/claude-opus-5-5`)

Per `kit/model_proxy/config.yaml:21`, `claude-opus-5-5` runs with `drop_params: false`, and `sample_submissions/pi-opus/harness.py:69-74` documents GCP Claude `COMPAT` rules. Every harness change we ship **must transfer identically to `claude-opus-5-5`**:

1. **NO `"claude" not in MODEL` special-cases or mid-conversation `reasoning_effort` mutation:** `pi-opus` specifies `"supportsMidConvoEffort": False`. Keep `self.effort` constant for the entire run.
2. **Forbidden request fields on Claude Opus 5.5 (`docs/models.md:171-175`):** Never send `temperature`, `top_p`, `top_k`, `budget_tokens`, `thinking: {"type": "disabled"}`, or forced `tool_choice` (`"required"` or named function). Keep `tool_choice` strictly `"auto"` or `"none"` and `max_completion_tokens=32000`.
3. **Strict role alternation & thinking-block integrity:** Never insert synthetic `assistant` turns (breaks Claude signed `thinking_blocks`). Never leave adjacent `user` turns (`Intervention 1` merges/replaces `self.messages[-1]` when `role == "user"`).
4. **No mid-conversation `system` messages or tool-list edits:** `compact()` already uses `role: "user"`; `connect_mcp()` runs once before the loop.

---

## 3. Environment Setup & Verified Fireworks Models

### Secrets (NEVER commit or print keys)
- Provide `FIREWORKS_API_KEY` via your remote session's `Settings > Environment` (or in the existing Codespace via `/home/vscode/.config/ple/fireworks.env`, `chmod 600`). Optionally provide `HF_TOKEN` if Hugging Face rate-limits dataset downloads.
- Create an untracked `chmod 600` env file outside the repo when running Harbor:
  ```bash
  umask 077
  printf 'FIREWORKS_API_KEY=%s\nMODEL_API_KEY=%s\n' "$FIREWORKS_API_KEY" "$FIREWORKS_API_KEY" > /tmp/fw.env
  ```
- **Important (`kit/check.py:823-827`):** `eval/run.py --env-file` forwards **only** model/judge secrets into containers (`No other variable of values reaches the serve container`). Harness feature flags (`TRACE_STDERR`, `LENGTH_RECOVERY`, etc.) **must** go inside the disposable `/tmp/.../submission.yaml` `env:` block.

### PLE Competition Kit (`google-research/ple`)
- If `/home/vscode/ple-workspace/ple` exists, use it; otherwise clone & install:
  ```bash
  git clone https://github.com/google-research/ple.git /tmp/ple
  cd /tmp/ple && uv sync
  ```
- Always validate the committed repo before pushing:
  ```bash
  cd /path/to/ple && uv run python -m kit validate /path/to/strap
  # Expect: ok: ple-agent-harness, google-cloud/claude-opus-5-5 (Claude Opus 5.5); egress none
  ```
- Requires Docker daemon access (Harbor runs agent + task + egress sidecar containers). Note disk space before pulling multi-task images (`df -h /`).

### Verified Live Fireworks Serverless Models (`https://api.fireworks.ai/inference/v1`)
We have ~$38.50 remaining of $40+ credits (`$1.492` spent across verified runs so far). Three distinct families passed 2-turn streaming tool-call + replay probes with HTTP `200` and `kit.spec.parse`:

| Family | Exact Fireworks `model_api` (`openai-compatible/...`) | Ctx | Vision (`img`) | Effort Verified | Approx. Serverless Cost (`in` / `cached` / `out` per 1M) | Role |
|---|---|---:|---|---|---|---|
| **DeepSeek** | `openai-compatible/accounts/fireworks/models/deepseek-v4p1-flash` | `1,048,576` | Yes | `max`, `high` | `$0.30` / `$0.006` / `$1.20` | Primary dev/ablation workhorse |
| **GLM** | `openai-compatible/accounts/fireworks/models/glm-5p3` | `1,048,576` | No | `max`, `high` | `$1.40` / `$0.26` / `$4.40` | Cross-model generalization |
| **GLM Flash** | `openai-compatible/accounts/fireworks/models/glm-5p3-flash` | `1,048,576` | Yes | — | `$0.15` / `$0.03` / `$0.50` | Budget GLM / vision checks |
| **Qwen** | `openai-compatible/accounts/fireworks/models/qwen4-max` | `262,144` | Yes | `high` | `$1.50` / `$0.075` / `$4.50` | 3rd family / vision tasks |

*(For `rubric` and `checks-judge` tasks, `eval/run.py` automatically falls back to your model on Fireworks as judge via `own_judge()` unless `JUDGE_BASE_URL`/`JUDGE_API_KEY`/`JUDGE_MODEL` are passed — consider setting `JUDGE_MODEL=accounts/fireworks/models/deepseek-v4p1-flash` explicitly to keep judge costs minimal when testing `glm-5p3` or `qwen4-max`.)*

### Disposable Trial Launch & Trace Parse Commands
Use `--attempts 2 --no-export` so transient `pypi.org` Docker build timeouts retry automatically at `$0` model cost:
```bash
TASK=data-center-site-model
MODEL="accounts/fireworks/models/deepseek-v4p1-flash"
STAGE="/tmp/strap-fw-run"
OUT="/tmp/run-${TASK}-$(date -u +%Y%m%dT%H%M%SZ)"
rm -rf "$STAGE" && mkdir -p "$STAGE"
cp /path/to/strap/{serve.py,taskbridge.py,requirements.txt,LICENSE} "$STAGE/"
cat > "$STAGE/submission.yaml" <<YAML
name: ple-agent-harness
model_api: openai-compatible/${MODEL}
model_base_url: https://api.fireworks.ai/inference/v1
install: >-
  uv venv --python 3.12 /opt/harness/venv
  && uv pip install --python /opt/harness/venv/bin/python -r {src}/requirements.txt
serve: /opt/harness/venv/bin/python {src}/serve.py
env:
  COMPACT_AT_TOKENS: "150000"
  TRACE_STDERR: "1"
YAML
cd /path/to/ple
uv run python eval/run.py "$STAGE" --env-file /tmp/fw.env --tasks "$TASK" --attempts 2 --no-export --out "$OUT"
```

To parse `TRACE_JSONL` turns from a trial's `agent/serve.log` cleanly (never pipe `docker logs` directly into `uv run` — redirect to a `/tmp/*.tmp` file first when inspecting live containers):
```bash
uv run --python 3.12 python - "$TRIAL_DIR/agent/serve.log" <<'PY'
import json, pathlib, sys
traces = [
    json.loads(ln[len("TRACE_JSONL "):])
    for ln in pathlib.Path(sys.argv[1]).read_text(errors="replace").splitlines()
    if ln.startswith("TRACE_JSONL ")
]
tot_in = sum((d.get("usage") or {}).get("input") or 0 for d in traces)
tot_c = sum((d.get("usage") or {}).get("cached") or 0 for d in traces)
tot_out = sum((d.get("usage") or {}).get("output") or 0 for d in traces)
len_empty = sum(
    1 for d in traces
    if d.get("finish") == "length" and not d.get("calls") and not (d.get("text") or "").strip()
)
print(f"turns={len(traces)} len_empty={len_empty} in={tot_in} cached={tot_c} out={tot_out}")
for d in traces:
  u = d.get("usage") or {}
  calls = [f"{c['name']}({c['arg_keys']},len={c['arg_len']})" for c in d.get("calls") or []]
  print(f"T{d['turn']:02d} {d['finish']} in={u.get('input')} c={u.get('cached')} out={u.get('output')} calls={calls}")
PY
```

---

## 4. Verified Results & Cross-Task Diagnosis So Far (`$1.492` Spent)

| Run | Commit / Mode | Model & Effort | Task (Grading) | Score | Verdict / Failure | Turns (`len_empty`) | Tokens (`in` / `cached` / `out`) | Cache % | Time | Est. Cost |
|---|---|---|---|---:|---|---:|---|---:|---:|---:|
| **R0** | `b4e5d02` (clean baseline) | `deepseek-v4p1-flash`, `max` | `data-center-site-model` (`checks`) | `0.000` | `EXTRACTION_FAILED` (`file:no_buildings`) | `6` (`3`) | `45,616` / `33,824` / `96,327` | `74.1%` | `466 s` | `$0.1193` |
| **R1** | `b4e5d02` (clean baseline) | `deepseek-v4p1-flash`, `high` | `data-center-site-model` (`checks`) | `0.000` | `EXTRACTION_FAILED` (`file:no_buildings`) | `5` (`3`) | `38,560` / `27,458` / `96,356` | `71.2%` | `457 s` | `$0.1191` |
| **R2** | `b4e5d02` (clean baseline) | `glm-5p3`, `max` | `data-center-site-model` (`checks`) | `0.000` | `EXTRACTION_FAILED` (`file:no_buildings`) | `6` (`3`) | `41,833` / `31,786` / `96,205` | `76.0%` | `822 s` | `$0.4456` |
| **R3** | `b4e5d02` (clean baseline) | `deepseek-v4p1-flash`, `max` | `lv-cable-sizing` (`checks-judge`) | Unmeasured | `evaluator: RuntimeError` (PyPI `pip install` timeout) | `0` (`0`) | `0` / `0` / `0` | — | `125 s` | `$0.0000` |
| **AB1-DCSM** | `b2ddce9` (Intervention 1) | `deepseek-v4p1-flash`, `max` | `data-center-site-model` (`checks`) | `0.000` | `EXTRACTION_FAILED` (`file:no_buildings`) | `24` (`11`: 4 streaks recovered, 5th hit cap) | `836,961` / `772,534` / `399,728` | `92.3%` | `1,961 s` | `$0.5036` |
| **AB1-RDD** | `b2ddce9` (Intervention 1) | `deepseek-v4p1-flash`, `max` | `roof-deck-design` (`checks`) | `0.000` | `ERR_NO_SUBMISSION` (`capture.json` empty) | `24` (`7`: 1 streak recovered, 2nd hit cap) | `1,028,652` / `953,616` / `230,095` | `92.7%` | `1,244 s` | `$0.3044` |

*(Note: A conditional `LENGTH_RECOVERY=0` control run on `roof-deck-design` was interrupted before completion.)*

### Proven Findings Across Tasks & Models
1. **Unmodified harness (`b4e5d02`) suffers a universal Groundhog-Day death:** Both `deepseek-v4p1-flash` (`max` and `high`) and `glm-5p3` (`max`) hit `max_completion_tokens=32000` inside hidden CoT at T03–T04 with `calls=[]`, `text=""`. Upstream `serve.py` dropped the empty turn, sent `"Continue the task..."`, repeated the exact same prompt `3` times, and exited on `nudges >= 2`.
2. **Intervention 1 (`b2ddce9`) cleanly breaks the exit bug with `92%+` prompt caching:** Recovered `4` cutoff streaks in `data-center-site-model` (`16` tool calls writing `work/` geometry scripts) and `T17–T18 -> T19` in `roof-deck-design` (`22` `bash` calls reading all PDFs/XLSX/DXF specs), with `0` HTTP `400` errors.
3. **Why both tasks still scored `0.000` under Intervention 1 alone:**
   - **CoT arithmetic spirals waste `88%–97%` of output tokens:** On `data-center-site-model`, `352k / 399.7k` (`88.1%`) output tokens were `11 × 32k` cutoffs doing Euclidean geometry/LOS by hand in CoT. On `roof-deck-design`, `224k / 230.1k` (`97.4%`) output tokens were `7 × 32k` cutoffs doing snow-drift/diaphragm/deflection math in CoT.
   - **Reset-on-tool-call lets cutoffs repeat indefinitely** across the session (`total_length_cuts` is not tracked).
   - **Deliverables are never written early:** Despite `16–22` productive tool calls and local scripts, neither run wrote an initial valid `submission/model.ifc` or `submission.zip` before hitting the final cutoff streak.
4. **Vision tasks caveat (`data-hall-mep-routing`, `data-hall-mep-routing-offset`):** Input folders contain **exclusively PNG drawing sheets** (`A-101.png` ... `M-101.png`). Text-only `custom-openai/serve.py` `read_file` returns `"is a binary file"` on PNGs, so solving those requires a future multimodal image inspection upgrade (note `deepseek-v4p1-flash`, `glm-5p3-flash`, and `qwen4-max` all support `supports_image_input=True`, as does `claude-opus-5-5`).

---

## 5. Exact Next Technical Steps (Phases 1–5)

Execute these phases in order, keeping `/workspaces/strap` clean and Stage-2-compatible at every commit:

### Phase 1: Implement & Unit-Test **Intervention 2** (`CoT-Offload + Early-Deliverable Discipline`)
Target file: `serve.py` (gated via `COT_DISCIPLINE` env var defaulting to `"1"` so A/B ablations stay clean):
1. **Tighten `SYSTEM` (`serve.py:132-147`) with two concise domain-agnostic rules** (strictly zero task-specific terms):
   - **Compute in code, not thought:** Keep hidden reasoning brief; never work out multi-step arithmetic, geometry, coordinate searches, or table lookups in thought—immediately write and run a short Python script via `bash`.
   - **Write a valid baseline deliverable early:** As soon as you understand the output contract/path, generate a minimal structurally valid deliverable at the exact target path and run any format/contract check early, then iterate—never wait until all optimization finishes to create the deliverable.
2. **Track cumulative `total_length_cuts` across `Agent.run()`** (in addition to consecutive `length_cuts`):
   - Never reset `total_length_cuts` on tool calls.
   - Pass `total_length_cuts` into `build_length_recovery`; once `attempt >= 2` or `total_length_cuts >= 2`, escalate the directive: explicitly forbid hand math/planning in CoT, require writing & executing a Python script in the next tool call, and remind the agent to generate an initial valid deliverable immediately if none exists yet.
   - Cap consecutive cutoffs at `MAX_LENGTH_CUTS = 4` (existing) and optionally total session empty-`length` cutoffs (e.g., `MAX_TOTAL_LENGTH_CUTS = 8`) so runaway loops cannot waste hours/budget.
3. **Verify offline (0 tokens) before committing:**
   - Unit tests covering `COT_DISCIPLINE=0` vs `1`, role alternation on `total_length_cuts >= 2`, `MAX_TOTAL_LENGTH_CUTS` cap, `py_compile`, and `uv run python -m kit validate /path/to/strap`.
   - Commit & push to `main`.

### Phase 2: Controlled Ablations on `data-center-site-model` & `roof-deck-design`
- Run **Ablation 2** (`data-center-site-model` and `roof-deck-design` on `deepseek-v4p1-flash`, `max`, `--attempts 2 --no-export`, `TRACE_STDERR: "1"`).
- Optionally run the interrupted `roof-deck-design` `LENGTH_RECOVERY=0` control (`--attempts 2 --no-export`) to complete the Stage 1 clean before/after matrix.
- Confirm drop in `len_empty` turns (`<< 7–11`), deliverable creation (`file:no_buildings` / `ERR_NO_SUBMISSION` eliminated), and positive verified scores (`> 0.0`).

### Phase 3: Expand to Stratified Dev Slice + **Intervention 3** (if needed)
- Evaluate across a 6–8 task stratified dev slice (`data-center-site-model`, `roof-deck-design`, `wind-diaphragm-shear`, `frame-extension-method`, `lv-cable-sizing`, plus `rubric` tasks like `fire-test-validation-memo` / `engineers-estimate-check` with Fireworks judge).
- Inspect `TRACE_JSONL` & verifier failures to design **Intervention 3** (candidates: multimodal image block support in `read_file` or a `view_image` tool for `data-hall-mep-routing` / PDFs, and a lightweight pre-exit deliverable existence/readability check matching `SYSTEM`'s `"Before you finish, open every deliverable again"` rule without ever peeking at tests).
- Once stable, consider scaling across all 29 dev tasks (`eval/dev_set.yaml`).

### Phase 4: Cross-Model Generalizability Matrix (`>= 2` Families)
- Re-run key dev tasks / slice on **`glm-5p3`** (or `glm-5p3-flash`) and **`qwen4-max`** (using `deepseek-v4p1-flash` as fixed judge on `rubric`/`checks-judge` if comparing harness quality cleanly).
- Watch your remaining Fireworks spend; keep clean CSV/JSON summaries of scores, turns, token/cache stats, and estimated USD cost for the writeup.

### Phase 5: Stage 1 Writeup & Submission Readiness Check
- Keep `docs/writeup/` updated with verified metrics (every number directly observed from `results.json`, `verifier/metrics.json`, and `TRACE_JSONL`).
- Keep `submission.yaml` pinned to `google-cloud/claude-opus-5-5` with `TRACE_STDERR` unset.
- Re-run `uv run python -m kit validate <repo_dir>` and smoke-test `LENGTH_RECOVERY=1` / `COT_DISCIPLINE=1` offline parity before final Stage 1 submission.

---

## 6. Session 2 Verified Status (`184eee0` Frozen, `$9.6013` Session 2 / `$11.0933` Combined)

- **Shipped Stage-2-Safe Interventions on `main` (frozen `serve.py` at `184eee0`):**
  - `5cb9f56`: Intervention 2 (`COT_DISCIPLINE=1` + `MAX_TOTAL_LENGTH_CUTS=8`) — proved 3-way causal improvement on `roof-deck-design`: `CTRL-LR0 (0.000)` / `AB1 (0.000)` -> **`0.2286`** (`valid=1`, `75` rows, `0.96` precision).
  - `2e21625`: Intervention 3 (`CONVERGENCE_GUARD=1` CoT circuit-breaker + `MAX_AGENT_TURNS=120`) — broke CoT re-entry on `data-center-site-model` (`file:no_buildings` -> **`1_schema PASS` 7-building IFC**).
  - `8bda053`: Intervention 3b (compaction-proof final-5-turn `[URGENT]` countdown + post-compaction re-assertion) — flipped **`wind-diaphragm-shear` (`0.000 -> 0.1492`)** and **`fire-test-validation-memo` (`CTRL-FTVM 0.000 @ 105t/$0.6246` & `P3-FTVM 0.000` -> `AB3b-FTVM 0.5769 @ 59t/$0.2199+$0.02j`)**, automated **`roof-deck-design` (`CTRL-LR0 0.000` -> `AB3b-RDD 0.2667 @ 74t/$0.7750`, 2.6x cheaper than `AB2-RDD`)**, and lifted the 5-task stratified DeepSeek mean from `0.3276` (`3/5` non-zero) to `0.4728` (`5/5` non-zero).
  - `184eee0`: Interventions 4 (`VISION_READ=1`, magic-byte `read_file` PNG/JPEG/GIF/WEBP <=3MB attachment + Vertex-Claude `cache_control` placement inside `content[-1]`, verified via `litellm==1.90.0` `VertexAIAnthropicConfig` with `drop_params=false`) and 5 (`EXIT_AUDIT=1`, single-shot natural-stop pre-exit audit) — on `AB4-MEP` (`data-hall-mep-routing`, `glm-5p3-flash`), read 12 PNG sheets/crops visually with zero HTTP 400s (`92.6%` cache, `$0.0996`, `0.0000` `ERR_VALIDATE` at T40 cap); on `AB5-LCS` (`lv-cable-sizing`, `deepseek-v4p1-flash`), lifted **`0.2509 -> 0.2738`** (`mean_p=0.684`, `F23=True`, hit T60 cap); on `AB5-FTVM` (`fire-test-validation-memo`, `deepseek-v4p1-flash`), inspected `OAS_wall_assembly_section.png` at T19, triggered `EXIT_AUDIT` once at T50, fixed paraphrased text/CSV units across T51–T55, and lifted **`0.5769 -> 0.6442` (`134.0 / 208.0` pts)** — raising the 5-task stratified DeepSeek mean to **`0.4909` (`5/5` non-zero)**.
- **3-Family Cross-Model Generalizability (`8bda053`, `JUDGE_MODEL=deepseek-v4p1-flash`):**
  - `landscape-sheet-revision`: DeepSeek **`0.9481`**, GLM-5.3-Flash **`0.7532`** (`$0.0605`), Qwen4-Max **`0.6623`**.
  - `lv-cable-sizing`: DeepSeek **`0.2738`** (`184eee0`) / **`0.2509`** (`2e21625`), GLM-5.3-Flash `0.0000` (`ERR_NO_SUBMISSION`), Qwen4-Max **`0.2842`**.
  - `wind-diaphragm-shear`: DeepSeek **`0.1492`**, GLM-5.3-Flash `0.0000` (`ERR_NO_SUBMISSION`).
- **Full Verified Logs & Writeup Tables:** See [`docs/writeup/EXPERIMENTS.md`](writeup/EXPERIMENTS.md), [`docs/writeup/runs.json`](writeup/runs.json), and [`docs/writeup/runs.csv`](writeup/runs.csv).

---

## 7. Final Stage-1 Status (`5e1df45` Frozen, `44` Completed Runs, `$17.3494` Combined Spend)

- **Frozen Commit (`5e1df45`):** Added **Intervention 5b (`EXIT_INVENTORY=1`)** (15s silent container probe surfacing modified/output paths, byte sizes, `zipfile.testzip()` health, `.csv`/`.json`/`.pdf`/`.py` checks, and `ifcopenshell.validate` errors into `EXIT_AUDIT` and once during final-5 countdown) plus Gemini role-alternation 400 fallback in `drop_images()` (`IMAGE_UNSUPPORTED`) and `MAX_AGENT_TURNS` honoring when `CONVERGENCE_GUARD=0`.
- **Dual Vertex Wire Validation (`litellm==1.90.0`):** Offline unit + wire suite passed cleanly for BOTH `google-cloud/claude-opus-5-5` (`AnthropicConfig`, `drop_params=False`, `EFFORT=max`, `CACHE_MARK=True` on `content[-1]`) AND `google-cloud/gemini-4-neon` (`effort_default.HIGHEST['gemini']=='high'`, `VertexGeminiConfig` + `_transform_request_body`, `drop_params=True`, `CACHE_MARK=False`), with disposable `kit validate` passing on both `google-cloud/claude-opus-5-5` (pinned in [`submission.yaml`](../submission.yaml)) and `google-cloud/gemini-4-neon`.
- **`5e1df45` Evaluation Wave (`18` runs, `$6.2563` incremental spend vs `$11.50` cap):**
  - **17/17 Single-Container Dev Coverage:** `11/17` (`64.7%`) non-zero, **mean `0.2069`** (`PA-CWF` `0.2444`, `PA-D26` `0.1869`, `PA-EOR` `0.1769`, `PA-SDS` `0.1529`, `PA-DTO` `0.0348`; remaining `6` zeros = `3 ERR_NO_SUBMISSION`, `2 ERR_EXEC`, `1 2_geometry FAIL`).
  - **`n=5` Matched Controls (`deepseek-v4p1-flash`):** Unmodified baseline mean **`0.0000` (`0/5`) -> `0.2664` (`4/5` non-zero, `+0.2664`)**, adding `CTRL-PA1 -> PA-CWF` (`0.0000 -> 0.2444`) and `CTRL-PA2 -> PA-EOR` (`0.0000 -> 0.1769`).
  - **3-Family Cross-Model Extensions:** `P4b-GLM-FEM` **`0.3441`** (`glm-5p3-flash`), `P4b-QWEN-FTVM` **`0.6442`** (`qwen4-max`, `16t`, `$0.2675`), and `P4b-QWEN-PA1` **`0.3389`** (`qwen4-max`, `50t`, `$1.3619`).
- **Stage-1 Deliverable Ready:** [`docs/writeup/STAGE1_WRITEUP.md`](writeup/STAGE1_WRITEUP.md) (`<= 2,000` words, 4 figures verified via [`runs.json`](writeup/runs.json)/[`runs.csv`](writeup/runs.csv)). Note: before switching `submission.yaml` to `google-cloud/gemini-4-neon` (optional Pareto candidate), run a live Vertex `kit check` smoke test once GCP credentials are attached.


