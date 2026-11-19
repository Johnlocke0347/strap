# PLE Competition Entry Plan — Google: Agent Harness on Physical-Engineering's Last Exam

**Last Updated:** 2026-11-19 (Phase 0)  
**Target Competition:** [Google - Agent Harness on Physical-Engineering's Last Exam (PLE)](https://www.kaggle.com/competitions/physical-engineerings-last-exam)  
**Official Kit & Repo:** [google-research/ple](https://github.com/google-research/ple) | [ple-bench.com](https://ple-bench.com) | [arXiv:2610.30537](https://arxiv.org/abs/2610.30537)  
**Dev Dataset:** [`google/physical-engineerings-last-exam`](https://huggingface.co/datasets/google/physical-engineerings-last-exam) (29 public dev tasks; gated)

---

## 1. Competition Goal, Deadline, and Prize / Pareto Mechanics

- **Timeline (observed from Kaggle / `ple-bench.com`):**
  - Competition Start: **November 9, 2026**
  - Final Submission Deadline: **January 5, 2027** (47 days / 7 working weeks from Nov 19, 2026)
  - Stage 1 Writeup Judging Complete (Top 100 advance): **January 19, 2027**
  - Stage 2 Hidden Test Evaluation & Winners Announced: **January 26, 2027**
- **Prizes (\$400,000 USD total):**
  - **1st Place:** \$250,000 USD | **2nd Place:** \$100,000 USD | **3rd Place:** \$50,000 USD
  - Awarded to the **top 3 entries by mean Stage 2 hidden-test score** (56 tasks × 3 runs = 168 trials, 0.0–1.0 scale) among entries that:
    1. Achieve a mean Stage 2 test score of **at least 0.138**, and
    2. Sit on the **Stage 2 performance-cost Pareto frontier** (undominated in `(mean_score, mean_cost_per_task)`).
  - Tie-breakers: Stage 1 Writeup score first, then earlier Kaggle submission timestamp.
- **Strategic Implication of Pareto + Top-3-by-Score:**
  - Any entry with higher mean score than every cheaper or equal-cost competitor is on the Pareto frontier; in particular, the highest-scoring qualifying entry overall is always undominated (1st place if ≥0.138), and 2nd/3rd places reward designs that either achieve top absolute scores OR deliver superior score at meaningfully lower token/dollar cost than higher-scoring entries.
  - Because co-authored task scoring (`s = 0.4p + 0.6*G*O'`) zeros out 60% of item credit whenever ANY hard constraint fails (`G = 0`), **preventing hard-gate failures without inflating token spend** gives the highest leverage on both score and Pareto efficiency.
- **Stage 1 Qualification Gate & Writeup Rubric (100 Points, Top 100 Advance):**
  - Maximum 2,000 words, must include **3 required figures** (architecture diagram, score-vs-cost plot, dev-set failure breakdown) plus a linked public GitHub commit SHA and valid `artifacts/`.
  - Rubric breakdown:
    1. **Insight & Failure Analysis (25 pts):** Non-obvious lessons about engineering agents, real dev-set failures, controlled ablations, and failed ideas documented honestly.
    2. **Engineering Reasoning (25 pts):** Concrete walkthrough of a dev-set task comparing agent trajectory vs. a licensed engineer's workflow.
    3. **Efficiency & Scaling (20 pts):** Dev-set scores plotted against compute budgets (tool calls, tokens, runtime) marking accuracy plateaus.
    4. **Cross-Model Generalizability (15 pts):** Public dev tasks tested across at least two models comparing score shifts and token costs.
    5. **Clarity & Visuals (15 pts):** Clear presentation for ML researchers with required figures under 2,000 words.

---

## 2. Verified Submission Contract (`google-research/ple`)

### 2.1 Repository Root & `submission.yaml` Schema
An entry is a **single GitHub commit** with repository size (including `.git` history) **≤ 1 GiB** (warned at 512 MiB) and an open-source license (`Apache-2.0` or `MIT`) at root:
- `submission.yaml` (≤ 16 KiB; validated by `kit/spec.py`)
- `serve.py` (or `harness/serve.py` invoked via `serve:`)
- `LICENSE` and `README.md`
- `artifacts/` (generated exclusively by `eval/run.py`, committed together with harness code; **must NOT be in `.gitignore`**)
- Supporting harness files (`requirements.txt`, `taskbridge.py`, prompts, solver/triage modules)

**Allowed keys in `submission.yaml`** (unknown keys and legacy `secrets`/`egress` keys are rejected):
- `name`: `2–39` chars matching `[a-z0-9][a-z0-9-]{1,38}`.
- `model_api`: ONE of the 8 `google-cloud/<id>` models (local-only prefixes `openai/`, `anthropic/`, `gemini/`, `openai-compatible/` fail `kit check` readiness).
- `install`: optional build command executed **once as root** inside `debian:bookworm` (`kit/builder/Dockerfile`: includes `uv` at `/opt/harness/bin/uv`, Node 22 at `/opt/harness/node`, `git`, `curl`, `build-essential`, `python3`), internet allowed, 30 min timeout.
  - **Only `/opt/harness` carries over to the serve container.** System packages via `apt-get` do NOT persist.
  - Python venvs MUST use `uv venv --python 3.12 /opt/harness/venv` (not `python3 -m venv`).
  - `{src}` expands to `/opt/harness/src`; `.git` and `artifacts/` (plus any top-level `artifact*` / `dev_artifacts*`) are stripped from `/opt/harness`.
  - Bundle size limits: `/opt/harness` ≤ 2 GiB packed, ≤ 8 GiB unpacked, no single file > 8 GiB.
- `serve`: required shell command starting the WebSocket server on `0.0.0.0:$PORT` within **120 seconds** (`{src}` and `{port}` expanded).
- `env`: optional quoted string `NAME: "value"` pairs. Cannot override `PORT`, `HOME`, `USER`, `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`, `NO_PROXY`, `NODE_USE_ENV_PROXY`, or `MODEL_*`/`OPENAI_*`/`ANTHROPIC_*`/`GOOGLE_GEMINI_BASE_URL`/`GEMINI_API_KEY`. Never store secrets here.

### 2.2 Three-Container Execution Architecture & Hard Limits
```
Build container (once)            Serve container (per task)             Task container (per task)
debian:bookworm + uv + Node 22    2 CPUs, 4 GB RAM, 512 PIDs           2-4 CPUs, 4-12 GB RAM locally
internet access, no task data     read-only root & /opt/harness        NO internet access
install -> packs /opt/harness     1 GB /tmp, 1 GB $HOME, uid 1000      project corpus + local MCP servers
                                  egress proxy -> model API ONLY       6-hour wall clock (21,600 s)
                                        |                                     ^
                                        +--- WebSocket (v1) <-> Evaluator ----+
```
- **Egress Proxy Rules (`kit/README.md`, `docs/models.md`):**
  - Outbound traffic goes strictly through `HTTPS_PROXY`/`HTTP_PROXY`/`ALL_PROXY` (`256 MiB` proxy RAM limit; connections idle for **30 minutes / 1800 s** are closed → stream long model generations or set timeout ≤ 1800 s).
  - Connects ONLY to declared model API endpoint. Provider-hosted tools (Gemini Google Search/URL context/code execution; Claude web search/web fetch/code execution; OpenAI `web_search_options`/hosted tools) return **HTTP 400**.
- **WebSocket Protocol v1 (`docs/protocol.md`, `sample_submissions/taskbridge.py`):**
  - Max frame size: **16 MiB** UTF-8 JSON; max **20 malformed frames** per task; max **8 concurrent** in-flight requests; run server with `ping_interval=None`.
  - Evaluator opens with `{"type": "task", "protocol": 1, "session": ..., "instruction": ..., "workdir": ..., "limits": {"agent_timeout_sec": 21600, "exec_timeout_sec": 600, "max_output_bytes": 100000, "max_write_bytes": 10000000}, "mcp_servers": [...]}`.
  - Harness requests: `exec` (fresh `bash -c` subshell; 120s default / 600s max; 100 KB head+tail output truncation; `cd`/env vars do NOT persist across calls), `read_file` (≤10 MB b64), `write_file` (≤10 MB b64, `append: true` for chunks), `http` (only to `mcp_servers` Streamable HTTP endpoints; tool catalogs can reach ~500 KB).
  - One-way messages: `log`, `usage` (`model`, `input_tokens`, `output_tokens`, `cache_read_tokens`), `done` (`final_message`), `error`.
  - Timeout handling: `cancel` message closes task container requests and gives **10 seconds** to send final `done` + `usage`. Always stop any background subprocesses before `done`.

### 2.3 Scoring, Artifacts, and Fair Play
- **Scoring (`docs/rules.md`, `arXiv:2610.30537`):**
  - Co-authored tasks with `tests/paper_score.py`: item score `s = 0.4 * p + 0.6 * G * O'`, where `p` is constraint fraction met, `G in {0, 1}` is the hard safety/feasibility gate (breaking any hard constraint caps the item at `0.4`), and `O' = clip((O - O_naive)/(1 - O_naive), 0, 1)`. Grader also verifies source-clause requirement registers against grounding documents.
  - Co-authored geometric/BIM tasks without `paper_score.py`: custom executable gates (`data-hall-mep-routing*` gives 0% on hard clash or unserved row; `data-center-site-model` caps infeasible designs at ≤50%).
  - Expert-authored `rubric` tasks & `checks-judge` narrative items: weighted binary rubrics judged by an LLM (`claude-opus-5-5-judge` on leaderboard) reading deliverable files + `final_message.md`. Prefer extractable formats (`.txt`, `.md`, `.csv`, `.json`, `.yaml`, `.py`, `.html`, `.xml`, `.docx`, `.xlsx`, `.pptx`, `.pdf`).
  - Faults: harness crash, protocol violation, HTTP 400, or timeout grade existing deliverables as-is; zero-output crashes before first model token retry up to 3 attempts.
- **Artifacts (`docs/artifacts.md`):**
  - Exported solely by `eval/run.py` into `artifacts/<task-id>/{files/<path>, final_message.md, [deleted.txt], [trajectory.json]}` + `artifacts/manifest.json` (`dev_set` SHA-256, `harness.tree` SHA-256, git blob IDs).
  - Limits: ≤95 MiB/file, ≤256 MiB & ≤2,000 files/task, ≤512 MiB & ≤10,000 files total, no symlinks, no Git LFS, no case-colliding paths, no API keys.
  - Pre-submit verification suite (from external `../ple-kit` repo):
    1. `uv run python -m kit artifacts <entry>`
    2. `uv run python eval/run.py --artifacts <entry>`
    3. `uv run python -m kit check <entry> --cancel-test --rebuild` (must print `ready to submit`)
- **Fair Play (`docs/rules.md`):**
  - Zero task-ID detection or dev-specific rules/answers. Harness must NEVER read graders, reference deliverables, or its own `artifacts/`. Never bypass egress proxy or use provider search/code tools. Never store or share hidden test prompts/files.

---

## 3. Google-Sponsored Models & Published Baseline Landscape

All 8 eligible models from `kit/models.py` (with published hidden-test baselines across 56 tasks × 3 runs from `ple-bench.com/leaderboard`):

| `model_api` | Supported APIs | Best Published Test Score (Harness) | Published Cost / Task | Published Time | API & Calling Caveats (`docs/models.md`) |
|---|---|---|---|---|---|
| `google-cloud/claude-opus-5-5` | OpenAI Chat, Anthropic Messages | **0.486** (`openhands`) / **0.483** (`claude-code`) | \$14.87 / \$17.12 | 66 / 63 min | Rejects `temperature`, `top_p`, `top_k`, `budget_tokens`, `thinking: disabled`, forced `tool_choice`. **MUST** set `"cache_control": {"type": "ephemeral"}` on system + newest msg; `max_tokens=32000`. |
| `google-cloud/gemini-4-argon` | OpenAI Chat, Gemini API | **0.411** (`claude-code`) / **0.406** (`agy`) | \$8.51 / \$7.70 | 67 / 73 min | Accepts `reasoning_effort`/`thinkingLevel` in `{low, medium, high}` (**NOT** `MAX`; `thinkingBudget` returns `400`). 1M unified context, max 65,536 output tokens. Auto-caches prefixes. |
| `google-cloud/gemini-3.8-flash` | OpenAI Chat, Gemini API | **0.282** (`openhands`) / **0.275** (`agy`) | \$3.21 / \$2.60 | 33 / 40 min | High speed & low cost; good secondary/budget candidate. Auto-caches. |
| `google-cloud/glm-5.2` | OpenAI Chat | **0.250** (`pi` / `codex`) | \$13.66 / \$12.57 | 109 / 121 min | Defaults to `max` reasoning; Pareto-dominated by Argon and Flash. |
| `google-cloud/gemini-3.1-pro-preview` | OpenAI Chat, Gemini API | **0.148** (`hermes`) / **0.138** (`agy`) | \$2.09 / \$2.47 | 12 / 15 min | Barely clears the 0.138 qualifying threshold. |
| `google-cloud/gpt-oss-120b` | OpenAI Chat | **0.046** (`openhands`) | \$0.14 | 52 min | 131k context window (`COMPACT_AT_TOKENS=90000`); far below 0.138 floor. |
| `google-cloud/gemma-4-26b` | OpenAI Chat | **0.045** (`openhands`) | \$0.61 | 109 min | Far below 0.138 floor. |
| `google-cloud/llama-4-maverick` | OpenAI Chat | **0.007** (`openhands`/`pi`) | \$0.18 / \$0.34 | 2 / 1 min | Far below 0.138 floor. |

**Key Research Findings (`arXiv:2610.30537`):**
- On the full 85 tasks, `Claude Opus 5.5` in `Claude Code` averages **50.6%** (53.1% Expert, 48.0% Co-authored; 27.0M tokens, 63 min, \$17.18/task). Co-authored tasks average **39.3M tokens / 97 min** vs. **15.6M / 31 min** for expert-authored tasks.
- **Hard-gate bottleneck:** On co-authored tasks, Opus 5.5 meets **91%** of individual constraints on average, yet only **41.3%** of deliverable items pass every hard constraint (`G = 1`) and unlock the 60% objective credit.
- **High task-level variance:** Mean 3-run range per task-harness cell is **15.4 points** (105/595 cells span ≥30 pts), making **3 runs per evaluation** essential.
- **Top Pareto Contenders for Phase 1 Evaluation:** `claude-opus-5-5` (ceiling score), `gemini-4-argon` (~50% lower cost, 1M context), and `gemini-3.8-flash` (low-cost Pareto + Stage 1 secondary model).

---

## 4. Recon of the 29 Public Dev Tasks (`dev_set.yaml` + HF Metadata)

*Note: Inspected from `eval/dev_set.yaml` and public Hugging Face API tree metadata (`?blobs=true`, 33,416 objects). Raw file contents require `HF_TOKEN` after accepting gated dataset terms (tracked in `OPEN_QUESTIONS.md`).*

### 4.1 Aggregate Statistics
- **Task count:** 29 dev tasks (vs. 56 hidden test tasks: 6 Structural, 9 Civil, 18 Electrical, 23 Mechanical).
- **Discipline split (dev):** Civil **9** (31.0%), Electrical **9** (31.0%), Mechanical **7** (24.1%), Structural **4** (13.8%). *(Note: Electrical + Mechanical represent 73.2% of hidden test vs. 55.2% of dev.)*
- **Grading split (dev):** `checks` **12** (41.4%), `rubric` **14** (48.3%; 12 MCP world + 2 non-MCP), `checks-judge` **3** (10.3%).
- **Scoring formula split (dev):** `paper_score.py` ($0.4p + 0.6 G O'$) **12** tasks; custom spatial/BIM clash-gate graders **3** tasks; weighted LLM rubric **14** tasks.
- **Corpus footprint (excluding container infra & tests):** **1,628** data files (**1,630** excluding root infra only), **418.12 MB** total, mean **56.1–56.2 files/task**, **14.42 MB/task** (range: 6–126 files; 0.03–102.86 MB).
- **File formats across all dev tasks:** `.pdf` **795** (48.8%, 273.13 MB), `.xlsx` **284** (17.4%, 8.71 MB), `.docx` **103** (6.3%, 3.83 MB), `.csv` **75** (4.6%, 32.71 MB), `.eml` **56**, `.dxf` **48**, `.sec` **45**, `.txt` **44**, `.md` **38**, `.png` **34** (19.93 MB), `.json` **26**, no-ext **21**, `.xml` **20**, `.py` **11**, `.ifc` **7** (60.89 MB), `.ies` **7**, `.fcstd` **6**, `.cc` **4**, `.idf` **2**, `.ply` **2** (4.95 MB), `.xls` **1**, `.hh` **1**.
- **Distractor & Revision Signals Observed:**
  - Explicit `SUPERSEDED` markers in filenames across disciplines (`AV-CR-2604_Geotechnical_Addendum_1_SUPERSEDED.pdf`, `SUPERSEDED_baseline_programme_revA.csv`, `M-401_ROOF_MECHANICAL_PLAN_RevB_SUPERSEDED.dxf`, `E-601_one_line_REV_A_SUPERSEDED.pdf`, `NSA-WR_EDS-26_..._rev2_SUPERSEDED.pdf`, `RFP_..._Amd0001_SUPERSEDED.pdf`).
  - Unlabeled multi-revision pairs (`RevA`/`RevB`, `REVB`/`REVC`, `Rev2`/`Rev4`), exact duplicate blobs (`landscape-sheet-revision` contains 112 paths across 56 unique blobs), and huge federal criteria/weather/IFC files (e.g., 53.8 MB UFC geotechnical manual, 35.6 MB IFC model, 8.1 MB NOAA weather CSV).
- **Shared Environments (`blobId` deduplication check):** All 14 `rubric` tasks share **4 base project environments** (`ee-w014` [5 electrical solar tasks], `DSR_Ph3` [3 civil site/landscape tasks], `ce01` [3 civil geotech/excavation tasks], `CFDME` [3 mechanical fire/CFD tasks]). All 15 co-authored tasks have unique environments (sharing only 3–7 public UFC/reference standards).

### 4.2 Full 29-Task Inventory & Work-Type Classification

**Work-Type Legend:**
- **Type A — Constraint-Satisfaction / Sizing / Cost Optimization (7 tasks):** Clean mathematical/code sizing, member selection, or economic optimization (`paper_score.py`, strong Phase 5 solver candidates).
- **Type B — 3D Spatial / CAD-BIM Layout & Clash-Free Routing (4 tasks):** 3D geometry/routing/construction sequencing (`IFC`, `PNG`, `CSV`), geometric clash/feasibility gates.
- **Type C — Structured Specification / Takeoff / Drawing Revision Packages (4 tasks):** Multi-document reconciliation, BoM takeoffs, SpecsIntact/`.sec`/`.xml` specs, revision packages.
- **Type D — Engineering Audits, Verifications & Decision Memos (14 tasks):** Expert-authored `rubric` tasks cross-referencing drawings, emails, logs, and MCP apps to write Word/PDF/memo deliverables.

| # | Task ID | Disc. | Grading | MCP | `paper_score` | Files | MB | Key Formats | Work Type | Split |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | `eor-review-corrections` | Struct | `checks-judge` | N | Y | 94 | 17.43 | pdf, csv, xml, xlsx | C: Drawing Revision Pkg | Dev-Tune |
| 2 | `roof-deck-design` | Struct | `checks` | N | Y | 33 | 4.10 | pdf, xlsx, dxf, ifc | A: Sizing / Design | Dev-Tune |
| 3 | `seismic-diaphragm-shear` | Struct | `checks` | N | Y | 42 | 9.59 | pdf, dxf, xlsx, ply | A: Load / Sizing | Dev-Tune |
| 4 | `wind-diaphragm-shear` | Struct | `checks` | N | Y | 39 | 3.40 | pdf, dxf, xlsx, ply | A: Load / Sizing | **HELD-OUT** |
| 5 | `data-center-site-model` | Civil | `checks` | N | N | 6 | 0.03 | md, ifc, json, py | B: 3D BIM Site Layout | Dev-Tune |
| 6 | `emergency-spillway-check` | Civil | `rubric` | Y | N | 57 | 0.97 | pdf, xlsx, eml, docx | D: Audit / Memo | Dev-Tune |
| 7 | `engineers-estimate-check` | Civil | `rubric` | Y | N | 57 | 0.97 | pdf, xlsx, eml, docx | D: Audit / Memo | Dev-Tune |
| 8 | `fill-compaction-acceptance` | Civil | `rubric` | Y | N | 56 | 1.45 | pdf, xlsx, docx, eml | D: Audit / Memo | **HELD-OUT** |
| 9 | `footing-settlement-verification` | Civil | `rubric` | Y | N | 56 | 1.45 | pdf, xlsx, docx, eml | D: Verification Memo | Dev-Tune |
| 10 | `foundation-strategy` | Civil | `checks-judge` | N | Y | 50 | 102.86 | pdf, xlsx, docx | A: Selection / Cost | Dev-Tune |
| 11 | `frame-extension-method` | Civil | `checks` | N | Y | 35 | 60.51 | csv, md, ifc | B: 4D Method / IFC | **HELD-OUT** |
| 12 | `landscape-sheet-revision` | Civil | `rubric` | N | N | 112 | 1.94 | pdf, xlsx, eml, docx | D: Revision / Memo | Dev-Tune |
| 13 | `shoring-design-verification` | Civil | `rubric` | Y | N | 56 | 1.45 | pdf, xlsx, docx, eml | D: Verification Memo | Dev-Tune |
| 14 | `backfeed-energization-reply` | Elec | `rubric` | Y | N | 96 | 5.23 | pdf, xlsx, docx, eml | D: Decision Reply | Dev-Tune |
| 15 | `data-hall-device-takeoff` | Elec | `checks` | N | Y | 39 | 35.43 | png, md, pdf | C: Takeoff & BOM | Dev-Tune |
| 16 | `division-26-specifications` | Elec | `checks` | N | Y | 126 | 20.46 | sec, pdf, docx, xml, ies | C: Spec Package | **HELD-OUT** |
| 17 | `lv-cable-sizing` | Elec | `checks-judge` | N | Y | 32 | 3.47 | pdf, dxf, xlsx, csv | A: Sizing / Cost Opt | Dev-Tune |
| 18 | `mv-conveyance-study` | Elec | `checks` | N | Y | 68 | 26.57 | pdf, csv, xlsx, dxf | A: Study / Cost Opt | Dev-Tune |
| 19 | `permission-to-operate-memo` | Elec | `rubric` | Y | N | 96 | 5.23 | pdf, xlsx, docx, eml | D: Decision Memo | Dev-Tune |
| 20 | `pre-application-capacity-response` | Elec | `rubric` | Y | N | 96 | 5.23 | pdf, xlsx, docx, eml | D: Utility Response | Dev-Tune |
| 21 | `solar-supplemental-review` | Elec | `rubric` | Y | N | 54 | 5.01 | pdf, xlsx, docx, eml | D: Review Memo | Dev-Tune |
| 22 | `solar-witness-test-package` | Elec | `rubric` | Y | N | 54 | 5.01 | pdf, xlsx, docx, eml | D: Scope & Schedule | **HELD-OUT** |
| 23 | `cooling-water-flush-plan` | Mech | `checks` | N | Y | 53 | 19.23 | pdf, dxf, docx, xlsx | C: MOP / Flush Plan | **HELD-OUT** |
| 24 | `data-hall-mep-routing` | Mech | `checks` | N | N | 9 | 1.34 | png, py, txt | B: 3D MEP Routing | Dev-Tune |
| 25 | `data-hall-mep-routing-offset` | Mech | `checks` | N | N | 9 | 1.32 | png, py, txt | B: 3D MEP Routing | Dev-Tune |
| 26 | `fire-solve-convergence` | Mech | `rubric` | Y | N | 51 | 1.14 | pdf, txt, xlsx, csv, eml | D: Disposition Memo | Dev-Tune |
| 27 | `fire-test-validation-memo` | Mech | `rubric` | N | N | 50 | 1.14 | pdf, txt, xlsx, csv, eml | D: Validation Memo | Dev-Tune |
| 28 | `heat-rejection-life-cycle-cost` | Mech | `checks` | N | Y | 52 | 75.06 | pdf, docx, xlsx, dxf, cc | A: Sizing / LCC Opt | Dev-Tune |
| 29 | `les-mesh-resolution` | Mech | `rubric` | Y | N | 51 | 1.14 | pdf, txt, xlsx, csv, eml | D: Basis Memo | Dev-Tune |

---

## 5. Locked Held-Out Validation Split (`seed=20261119`)

To prevent overfitting to dev tasks while keeping enough tuning coverage, **6 of 29 dev tasks (20.7%)** were selected deterministically via `random.Random(20261119)` stratified across 6 pre-defined `(discipline × grading)` strata strictly from `dev_set.yaml` metadata before reading any task files:

1. `wind-diaphragm-shear` — Stratum: Structural co-authored (`checks`, `paper_score.py`)
2. `frame-extension-method` — Stratum: Civil co-authored (`checks`, `paper_score.py`)
3. `division-26-specifications` — Stratum: Electrical co-authored (`checks`, `paper_score.py`)
4. `cooling-water-flush-plan` — Stratum: Mechanical co-authored (`checks`, `paper_score.py`)
5. `fill-compaction-acceptance` — Stratum: Civil expert-authored (`rubric`, MCP)
6. `solar-witness-test-package` — Stratum: Electrical expert-authored (`rubric`, MCP)

**Strict Firewall Rules (Phases 1–5):**
- **NEVER** read held-out task prompts, environment files, agent logs, trajectories, or per-task failure diagnostics while designing or tuning the harness.
- At phase evaluation checkpoints, report **ONLY aggregate held-out metrics** (mean score, gate-pass rate, mean tokens, mean cost, mean wall time) alongside dev-tune (23 tasks).
- *Caveat recorded for writeup transparency:* The 2 held-out rubric tasks share project environments (`ce01`, `ee-w014`) with dev-tune rubric tasks, though their instructions and deliverables differ. Therefore all triage, checklist, and solver heuristics must be 100% generic (never referencing project folder names, utility names, or corpus-specific patterns).

---

## 6. Phased Execution Plan (Phases 0–7)

### Phase 0: Recon and Plan *(Current Phase)*
- **Deliverables:** Repository scaffolding, `.gitattributes`, `.gitignore`, `PLAN.md`, `OPEN_QUESTIONS.md`, `PROGRESS.md`.
- **Exit Gate:** User reviews `PLAN.md` + `OPEN_QUESTIONS.md` and replies `"go"`.

### Phase 1: Baseline and Eval Infrastructure
- **Environment Provisioning:** Set up Linux/Docker/Harbor evaluation host (≥6 CPUs, ≥16.25 GB RAM, ≥50 GB free disk — see §8 & `OPEN_QUESTIONS.md`), clone `google-research/ple` into sibling `../ple-kit`, configure `HF_TOKEN`, `VERTEXAI_PROJECT` / `MODEL_PROXY_URL`, and `claude-opus-5-5-judge`.
- **Harness (`harness/` + root `submission.yaml`, `requirements.txt`):**
  - Minimal plain-agent loop built on `taskbridge.py` WebSocket serve protocol (`serve.py`, `agent.py`, `tools.py`).
  - Tools: `bash` (120s/600s cap), `read_file` (with byte/line bounds), `write_file`, and MCP Streamable-HTTP tool bridge for `mcp_servers`.
  - Model adapter: OpenAI-compatible client reading `MODEL_BASE_URL`/`MODEL_API_KEY`, streaming + exponential backoff on `429`/`5xx`/timeouts (never retry `400`), automatic Claude `cache_control: {"type": "ephemeral"}` breakpoints, Gemini 4 Argon `reasoning_effort="high"` (no `thinkingBudget`), context compaction/truncation guard, and deadline-aware wrap-up (`WRAP_UP_SEC=240`) + `cancel` handler.
  - Strictly adheres to container limits (2 CPU, 4 GB RAM, 512 PIDs, 1 GB `/tmp`, read-only `/opt/harness`).
- **Eval Runner (`eval/runner.py`):**
  - Wraps `../ple-kit/eval/run.py` for 3 runs per task; logs normalized score, binary hard-gate pass/fail `G` (extracted offline from verifier output post-run, NEVER accessible to harness), token breakdown (`input`, `cache_read`, `output`), USD cost (per competition pricing table once confirmed), wall time, and tool-call count into `logs/` (gitignored).
- **Model Selection Bake-Off:**
  - Compare top `google-cloud/<id>` contenders (`claude-opus-5-5`, `gemini-4-argon`, `gemini-3.8-flash`; tiered screening first if API budget constrained per `OPEN_QUESTIONS.md`, followed by full 3×29 baseline on chosen model + secondary model for Stage 1 rubric).
  - Produce comparison table (Dev-Tune vs. Held-Out score, gate-pass rate, tokens, USD cost, wall time) and lock **ONE** `model_api`.

### Phase 2: Failure Analysis
- Inspect **ONLY the 23 dev-tune tasks** from Phase 1 baseline runs (zero inspection of the 6 held-out tasks).
- Classify every hard-gate failure (`G = 0`), zero-score task, and major rubric deduction into a mutually-exclusive taxonomy with counts, share of lost points, and anonymized concrete examples:
  1. Missed normative requirement / code clause
  2. Superseded revision / wrong authority document used
  3. Unit or dimensional conversion error
  4. Physical / geometric / safety infeasibility (`G = 0`)
  5. Arithmetic / formula / spreadsheet calculation error
  6. Deliverable path, schema, or required format mismatch
  7. MCP tool omission / state error (e.g., failing to save/submit in world apps)
  8. Context overflow / premature stop / timeout / protocol error
- Write `docs/writeup/failure_analysis.md` (feeds the 25-point Stage 1 rubric section + Figure 3) and link each Phase 3–5 intervention to the largest point-loss buckets.

### Phase 3: Provenance Filter and Context Pruning
- **Generic Triage Engine (`harness/triage.py`, zero task-specific rules):**
  - Executed once at task start inside the task container over `workdir`/`files`:
    1. Content hashing (`sha256`) to deduplicate identical files copied across directories.
    2. Generic revision & status parser on filenames, paths, and first-page headers (`SUPERSEDED`, `VOID`, `DRAFT`, `OBSOLETE`, `PRELIMINARY`, `Rev[A-Z0-9]+`, `v[0-9]+`, dates, `Addendum`/`Bulletin`/`Change`) constructing `supersedes` edges and authority tiers (`criteria/code` > `latest drawing/spec` > `schedule/report` > `correspondence` > `superseded/archive`).
    3. Structural sheet/tab filtering & TOC indexing for huge PDFs/CSVs/XLSXs (indexing page/sheet headings so the agent reads only relevant sections instead of dumping 50 MB manuals).
  - Writes a structured provenance manifest inside `/tmp` (with `authority`, `date`, `supersedes`, `confidence`, `status: active|pruned`, `reason`) and gives the agent: (a) the compact active-corpus manifest + TOC index in initial context, and (b) a `restore_pruned_file(path)` tool fallback so any conservatively pruned file remains 100% recoverable with an audit log.
- **Evaluation:** 3-run ablation vs. Phase 1 baseline on dev-tune (23) AND held-out (6): score, gate-pass rate, input/cached/output tokens, USD cost.

### Phase 4: Constraint Recall Audit
- **Normative Requirement Extractor (`harness/audit.py`):**
  - Scans active/pruned documents to extract binding normative requirements (`shall`, `must`, `minimum`, `maximum`, `not less than`, `not more than`, `not to exceed`, code limit tables, and deliverable format/path instructions) into a source-cited checklist (`req_id`, `source_file`, `page_or_sheet`, `clause`, `requirement_summary`, `numeric_bound`, `unit`, `hard_or_soft`).
- **Pre-Finalization Verification Gate:**
  - Before the agent can finalize (`done`), a mandatory audit turn checks every checklist item against the produced deliverable files and `final_message` summary, explicitly flagging or repairing every `UNVERIFIED` or `VIOLATED` item (no silent drops) and verifying cited-clause registers match source docs.
- **Evaluation:** 3-run ablation vs. Phase 3 and baseline on dev-tune AND held-out.

### Phase 5: Gate Checker and Selective Solver Path
- **Deterministic Gate Checker (`harness/gate_check.py`, lightweight Python ≤ 2 CPU / 4 GB):**
  - Runs fast, exact, domain-agnostic deterministic checks before wrap-up:
    1. *Deliverable Existence, Path & Schema Check:* required files exist at exact non-empty paths, valid `.xlsx`/`.docx`/`.pdf`/`.dxf`/`.ifc`/`.json` parsability, required sections/columns present.
    2. *Unit & Dimensional Consistency Check:* flags mismatched units (e.g., kW vs. kVA, psi vs. psf, ft vs. m, AWG vs. kcmil, GPM vs. L/s) across deliverables vs. extracted Phase 4 bounds.
    3. *Independent Arithmetic & Formula Audit:* recomputes XLSX/CSV totals, subtotals, voltage drops, weighted sums, and cost rollups independently in Python (catching formula errors and stale cached Excel values).
    4. *Lightweight Geometric / Clearance Check:* bounding-box, setback, and coordinate collision checks on DXF/IFC/coordinate outputs when geometry is present (no heavy CFD/FEA).
- **Selective Solver Router (`harness/solver.py`):**
  - Classifies tasks by mathematical formulation structure (NEVER task ID) to identify clean sizing / selection / cost-minimization problems (starting with 2–3 dev-tune families, e.g., wire/conduit sizing, foundation/equipment selection, structural diaphragm/deck sizing).
  - Extracts variables, discrete catalog options, objective function, and constraints into a formal model solved via `scipy` / `ortools` / `z3-solver` (installed in `/opt/harness/venv`), then renders the verified optimal solution into the target deliverable.
  - **Mandatory Completeness Gate:** Verifies 1-to-1 coverage of every hard Phase 4 checklist item in the extracted solver model before accepting solver output; if coverage is incomplete or solver returns `INFEASIBLE`/`ERROR`, automatically falls back to the pruned-context + gate-checked agent loop.
- **Strict Ablation Discipline:** Evaluate (a) Gate Checker alone vs. Phase 4, and (b) each Selective Solver formulation family incrementally on dev-tune + held-out (3 runs each).

### Phase 6: Evaluation Against Targets
- Run full 3-run evaluation comparing final harness vs. Phase 1 plain baseline (same chosen `model_api`), reporting dev-tune (23) and held-out (6) separately:
  - **Exceptional Target:** **+8 points** mean score over plain baseline, **≥60% hard gate-pass rate**, **tokens per task flat or lower**.
  - **Noise Floor:** **< +3 points** difference is treated as noise.
- Also run secondary sponsored model across dev tasks (for Stage 1 Cross-Model Generalizability, 15 pts) and record compute/token scaling curves (for Efficiency & Scaling, 20 pts).
- **Honest Decision:** If target gains are not realized (or solver hurts generalizability/cost), drop non-performing components per Week-3 fallback rule and report negative results transparently.

### Phase 7: Packaging, Container Verification, and Stage 1 Writeup
- Finalize clean git tree: `submission.yaml` (single `google-cloud/<id>`), `harness/`, `LICENSE` (Apache-2.0 or MIT), `README.md` (exact reproduction instructions).
- Generate official `artifacts/` across all 29 dev tasks via `eval/run.py` on the exact final harness commit (`git add -A` together so `manifest.json` `harness.tree` matches `HEAD`).
- Run full constrained-container verification:
  - `uv run python -m kit artifacts <entry>`
  - `uv run python eval/run.py --artifacts <entry>`
  - `uv run python -m kit check <entry> --cancel-test --rebuild` → verify `ready to submit`.
  - Verify repo + `.git` size < 1 GiB (squash prior experimental history if needed while preserving final clean commit).
- Author `docs/writeup/stage1_writeup.md` (≤ 2,000 words) with all 5 rubric sections and 3 required figures (architecture diagram, score-vs-cost Pareto/scaling chart, dev-set failure breakdown & ablations, plus honest limitations & failed ideas).

---

## 7. Week-by-Week Schedule (Nov 19, 2026 – Jan 5, 2027)

| Week | Dates | Phases & Milestones | Key Outputs / Gate |
|---|---|---|---|
| **Week 1** | Nov 19 – Nov 25 | Phase 0 sign-off; provision Linux/Docker VM, HF & Vertex proxy; Phase 1 minimal harness + eval runner + model bake-off | Locked single `google-cloud/<id>` model; 3-run baseline scores + cost table (**Gate 1**) |
| **Week 2** | Nov 26 – Dec 2 | Phase 2 baseline failure taxonomy (dev-tune only) + `failure_analysis.md`; start Phase 3 provenance triage & pruning | `docs/writeup/failure_analysis.md` (**Gate 2**); Phase 3 prototype |
| **Week 3** | Dec 3 – Dec 9 | Finish Phase 3 (3-run dev + held-out); implement & evaluate Phase 4 constraint recall audit | Phase 3+4 ablation metrics; **Week-3 Decision Gate (Gate 3)** |
| **Week 4** | Dec 10 – Dec 16 | Phase 5 deterministic gate checker + selective OR-Tools/Z3/SciPy solver path with completeness gate | Ablated Gate Checker & Solver metrics (**Gate 4**) |
| **Week 5** | Dec 17 – Dec 23 | Phase 6 full 3-run target eval (dev-tune vs. held-out), secondary model eval, scaling plots | Target check (**Gate 5**: +8 pts / ≥60% gate / ≤ tokens or fallback) |
| **Week 6** | Dec 24 – Dec 30 | Phase 7a freeze harness, run official 29-task `eval/run.py` for `artifacts/`, `kit check --cancel-test --rebuild`, draft writeup + 3 figures | `ready to submit` verification; draft Stage 1 writeup |
| **Week 7** | Dec 31 – Jan 5 | Phase 7b independent fair-play/diff/size audit, finalize writeup (≤2k words), push GitHub commit & submit on Kaggle (**target Jan 3**, 48h buffer) | Submitted commit SHA & Kaggle Writeup (**Gate 6**, hard deadline **Jan 5, 2027**) |

---

## 8. Decision Gates

| Gate | Timing | Condition to Advance | Pivot / Fallback Action |
|---|---|---|---|
| **Gate 0** | End of Phase 0 | User approves `PLAN.md`, confirms license, and resolves `OPEN_QUESTIONS.md` blockers (compute host, `HF_TOKEN`, Vertex budget) | Hold Phase 1 until compute & dataset credentials are ready |
| **Gate 1** | End of Phase 1 | `kit check --cancel-test` passes; 3-run baseline logged for candidate models; ONE `model_api` selected on score/cost | Switch eval subset size or candidate model if API budget bottlenecked |
| **Gate 2** | End of Phase 2 | ≥90% of baseline dev-tune gate failures classified with point-loss attribution | Re-inspect raw trajectories on uncategorized failures before building Phase 3 |
| **Gate 3 (Week 3)** | **Dec 9, 2026** | Phase 3+4 achieves ≥ +3 pts over baseline on dev-tune AND held-out without blowing token budget | **Mandatory Pivot Check:** If Phase 3+4 gains < +3 pts by Week 3, prepare to cut Phase 5 solver and focus strictly on **provenance pruning + deterministic gate checker** |
| **Gate 4** | End of Phase 5 | Gate checker + selective solver beats Phase 4 on held-out in ≥1 solver family with 0 completeness-bypass regressions | Drop solver router if it adds latency/regressions; retain deterministic Gate Checker only |
| **Gate 5** | End of Phase 6 | Exceptional target (+8 pts, ≥60% gate pass, tokens ≤ baseline) OR clear net Pareto improvement (> +3 pts noise floor) | Execute fallback cut to pruning + gate checker only and re-verify in 3-run eval |
| **Gate 6** | **Jan 3, 2027** | `kit check --cancel-test --rebuild` prints `ready to submit`; `eval/run.py --artifacts` matches `manifest.json`; repo < 1 GiB; no dev hardcoding; writeup ≤2,000 words + 3 figures | Freeze latest passing commit and abort risky late edits |

---

## 9. Local Environment Audit & Operational Risks

Verified local workstation state on `2026-11-19`:
- **Host:** Windows 10 Pro (`10.0.19045`), Intel Core i7-4790 (4 cores / 8 logical), **8 GB total RAM (1.2 GB free)**, `C:` **8.8 GB free**, `D:` **190.7 GB free**.
- **Tools present:** `python 3.12`, `node v24+`, `uv 0.12.9`, `git`, `gh 2.104.0` (`Johnlocke0347`).
- **Tools missing locally:** **No `docker`**, **no WSL2 Linux distribution**, **no `gcloud`**, **no `harbor`**, **no `HF_TOKEN`**.
- **Gap vs. `eval/run.py` minimum requirements (`eval/README.md`):** Running the dev set locally requires **Linux / WSL2 + Docker**, **≥6 CPUs**, **≥16.25 GB RAM** (largest task + serve/egress stack), and **~40–60 GB disk** (including ~17 GB world images). Thus Phase 1 MUST run Docker/Harbor evaluations on an external Linux VM / GCP instance (while code/planning/analysis can remain in git here).
- **API Cost Risk:** At published `ple-bench.com` per-task costs, 1 full 29-task × 3-run sweep (87 trials) costs roughly ~\$1,300–\$1,500 on `claude-opus-5-5`, ~\$700 on `gemini-4-argon`, or ~\$225 on `gemini-3.8-flash` (plus judge calls). Phase 1 will use `OPEN_QUESTIONS.md` budget confirmation to scope multi-model screening efficiently before running full 29×3 sweeps.
