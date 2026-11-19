# Progress Log

Append-only engineering log. After every meaningful step, append an entry with:
**Date | Phase | What was done | Metrics | Decisions and why | Blockers | Next step**.

---

## 2026-11-19 — Phase 0: Recon and Plan

- **Date:** 2026-11-19
- **Phase:** Phase 0 — Recon and Plan
- **What was done:**
  - Read `google-research/ple` repository docs and specs (`README.md`, `docs/{rules,models,protocol,artifacts}.md`, `kit/{README.md,models.py,spec.py,builder/Dockerfile,model_proxy/config.yaml}`, `eval/{README.md,dev_set.yaml,run.py}`, `sample_submissions/{README,minimal/serve.py,plan-verify/serve.py,*/submission.yaml}`).
  - Read `ple-bench.com` (`/`, `/competition`, `/competition/guide`, `/competition/agents`, `/leaderboard`, `/tasks`), PLE benchmark paper `arXiv:2610.30537`, and Kaggle competition search results.
  - Queried Hugging Face dataset metadata (`google/physical-engineerings-last-exam?blobs=true`, 33,416 tree objects) to inventory all 29 dev tasks without accessing gated task contents.
  - Audited local workstation hardware/software (`Windows 10 Pro`, `i7-4790`, 8 GB RAM, disk space, installed CLIs).
  - Generated deterministic stratified held-out split (`seed=20261119`) strictly from `eval/dev_set.yaml` metadata.
  - Initialized git repository (`main`), created `.gitattributes` (LF enforcement), `.gitignore` (explicitly preserving `artifacts/`), directory placeholders (`harness/`, `eval/`, `logs/`, `docs/writeup/`), `PLAN.md`, `OPEN_QUESTIONS.md`, and `PROGRESS.md`.
- **Metrics:**
  - **Dev set inspected:** 29 tasks, 1,628 non-infra data files (1,630 excluding root infra only), 418.12 MB total (mean 56.2 files & 14.42 MB/task).
  - **Discipline split (dev):** Civil 9, Electrical 9, Mechanical 7, Structural 4.
  - **Grading & formula split (dev):** 14 `rubric` (12 MCP world + 2 non-MCP, sharing 4 project worlds), 12 `checks`, 3 `checks-judge`; 12 tasks use `paper_score.py` ($0.4p + 0.6 G O'$).
  - **Work-type split (dev):** 7 sizing/cost optimization (Type A), 4 3D spatial/CAD-BIM routing (Type B), 4 spec/takeoff/revision packages (Type C), 14 audit/verification/decision memos (Type D).
  - **Published baseline reference (56 hidden tasks, `ple-bench.com`):** `claude-opus-5-5` 0.486 (`openhands`, \$14.87/task) / 0.483 (`claude-code`, \$17.12/task); `gemini-4-argon` 0.411 (`claude-code`, \$8.51/task); `gemini-3.8-flash` 0.282 (`openhands`, \$3.21/task). Paper reports only 41.3% hard-gate passage (`G = 1`) for Opus 5.5 on co-authored items despite 91% average constraint satisfaction.
  - **Held-out split locked:** 6 / 29 tasks (20.7%) via `seed=20261119`.
- **Decisions and why:**
  - Locked the 6-task stratified held-out split (`wind-diaphragm-shear`, `frame-extension-method`, `division-26-specifications`, `cooling-water-flush-plan`, `fill-compaction-acceptance`, `solar-witness-test-package`) before downloading any task files to eliminate selection bias and leakage.
  - Enforced LF line endings via `.gitattributes` and left `artifacts/` unignored in `.gitignore` so future builds pass `kit check`.
  - Documented hardware and API cost constraints upfront rather than assuming local execution would work.
- **Blockers:**
  - Local Windows host lacks Docker/WSL2 and has only 8 GB RAM (1.2 GB free) and 8.8 GB free on `C:`, below `eval/run.py`'s ≥16.25 GB RAM + Linux Docker requirement.
  - `HF_TOKEN` and `VERTEXAI_PROJECT` (plus API budget decision) not yet configured.
  - Kaggle authenticated Rules / Pricing / Submission quota tabs could not be scraped without login; recorded in `OPEN_QUESTIONS.md`.
- **Next step:** Wait for user approval of `PLAN.md`, answers to `OPEN_QUESTIONS.md`, and `"go"` before beginning Phase 1.

---

## 2026-11-19 — Phase 1 (Build Only): Starter Harness, Eval Runner, Logging & Mock Suite

- **Date:** 2026-11-19
- **Phase:** Phase 1 (Build Only) — Baseline & Eval Infrastructure
- **What was done:**
  - Cloned `google-research/ple` into sibling directory `d:\ple-kit` (outside entry repo) at commit `8320f0402fdca9f42476607f72bcfd5271cd50c9`.
  - Created `pyproject.toml` and synced Python 3.12 dev environment via `uv sync --dev` (`openai==3.26.1`, `websockets==15.0.1`, `pyyaml`, `pytest`, `pytest-asyncio`, `ruff`, `mypy`, `types-pyyaml`).
  - Built `submission.yaml` + `harness/` starting directly from `sample_submissions/custom-openai`: vendored `harness/taskbridge.py` and `harness/requirements.txt` verbatim, added stdlib-only `harness/telemetry.py` and `harness/hooks.py`, and minimally instrumented `harness/serve.py` for turn/tool/token/retry/compaction/finish telemetry plus Phase 3–5 extension hooks.
  - Built offline evaluation & logging infrastructure: `eval/splits.py` (enforcing the 6 held-out / 23 dev-tune split + inspection firewall), `eval/pricing.py`, `eval/verifier_parser.py`, `eval/logging_utils.py`, `eval/mock_env.py` (local SSE OpenAI server, MCP server, PLE Protocol v1 WebSocket evaluator, 4 deterministic mock tasks), and `eval/runner.py`.
  - Built 15 offline unit/integration tests across `tests/test_harness_mock.py`, `tests/test_eval_infra.py`, and `tests/test_fair_play_and_contract.py`.
  - Appended Section C (Phase 1 deferred runtime checks) to `OPEN_QUESTIONS.md`.
- **Metrics:**
  - **Static analysis & spec validation:** `ruff check .` = 0 errors; `mypy .` = 0 errors (13 source files); `kit.spec.load()` = `ok` (`ple-agent-harness`, `google-cloud/claude-opus-5-5`).
  - **Test suite (`pytest -v`):** **15/15 PASSED** in `37.89s` (covering file tools, direct & >128-tool catalog MCP discovery, bash+edit_file, HTTP 429 retry recovery, Claude `cache_control` vs Argon `reasoning_effort`, mid-stream `cancel`, split firewall, pricing, verifier parsing, CLI runner, fair-play AST check, and LF line endings).
  - **12-trial offline mock baseline (`python -m eval.runner --mode mock --runs 3 --experiment-id phase1-mock-smoke`):** Mean score `0.8250` (`std = 0.0000`), gate pass rate `75.0%` (`9/12`), mean tokens `886`, mean time `0.23s`, mean tool calls `2.0` (`mock-smoke-hello`: `1.0000`, `mock-mcp-secret`: `1.0000`, `mock-sizing-pass`: `1.0000`, `mock-sizing-gate-fail`: `0.3000` / `0.0%` gate). Zero paid API calls made.
  - **PLE dry-run (`--mode ple --split dev_tune --runs 3 --dry-run`):** Verified `23` dev-tune tasks × `3` runs planned cleanly and pre-flight blockers reported cleanly.
- **Decisions and why:**
  - Kept `d:\ple-kit` outside the entry repository to avoid triggering `kit check`'s `competition_clone` warning and repository size bloat.
  - Made `eval/pricing.py` rates explicitly `verified=False` placeholders until Kaggle's official Stage 2 list-price table is confirmed (`OPEN_QUESTIONS.md` A.1).
  - Validated `submission.yaml` via `kit.spec.load()` on Windows (`win32`) because upstream `kit/build.py` imports POSIX-only `fcntl`; full `kit validate` / `kit check` CLI remains queued for the Linux eval host.
- **Blockers:**
  - Deferred until Linux/Docker VM + `HF_TOKEN` + `VERTEXAI_PROJECT`/budget are ready: full `kit check --cancel-test --rebuild`, inspecting real `tests/paper_score.py` verifier output schema, and running the 3-run sponsored model bake-off (`claude-opus-5-5`, `gemini-4-argon`, `gemini-3.8-flash`) to lock ONE `model_api` (`OPEN_QUESTIONS.md` Sections B & C).
- **Next step:** Stop here for Phase 1 (Build Only) and wait for `"go"` (plus infrastructure/budget answers) before executing live PLE baselines or advancing to Phase 2.

---

## 2026-11-19 — Phase 1b (Build Only): Ubuntu VM Bootstrap, Gemini 3.8 Flash Runbook & $5 Spending Cap

- **Date:** 2026-11-19
- **Phase:** Phase 1b (Build Only) — VM Setup, Runbook & Spending Guardrail
- **What was done:**
  - Created `scripts/setup_vm.sh`: idempotent Ubuntu bootstrap installing Docker Engine, `uv`, Python `3.11` & `3.12`, `harbor==0.20.0 --with websockets`, cloning `google-research/ple` and `$HARNESS_REPO_URL` side-by-side (`~/ple-workspace/{ple,ple-agent-harness}`), syncing both `uv` environments, and running `hf auth login --token "$HF_TOKEN"` using env vars only.
  - Created `scripts/litellm_aistudio.yaml` and `scripts/start_aistudio_proxy.sh`: local LiteLLM proxy mapping `gemini-3.8-flash` and `gemini-3.8-flash-judge` to `gemini/gemini-3.8-flash` via `GEMINI_API_KEY` + `MODEL_PROXY_KEY`.
  - Created `RUNBOOK.md`: copy-paste beginner guide from fresh Ubuntu VM setup through `~/ple-local.env`, AI Studio proxy startup, throwaway `local/flash-smoke` branch (`google-cloud/gemini-3.8-flash`), `kit check`, single-task 1-run `data-center-site-model` (`checks`, non-MCP, zero judge cost) with `--max-cost-usd 5.0`, log inspection, and returning to clean `main`.
  - Implemented `$5.00` default spending cap (`DEFAULT_MAX_COST_USD = 5.0`, `--max-cost-usd`, `--budget-poll-sec`, `EXIT_BUDGET_EXCEEDED = 3`) and per-run `[cost]` stdout summary in `eval/runner.py` (`format_run_cost_line`, `estimate_results_json_cost`, `_run_ple_subprocess_with_budget`, `_terminate_subprocess_gracefully`) and `eval/mock_env.py` (`run_mock_round`).
  - Documented the 3 local-dev model configuration options vs. `submission.yaml`'s `google-cloud/<id>` contract and AI Studio quota/slug checks in `OPEN_QUESTIONS.md` Section C.4.
  - Added 4 offline tests in `tests/test_eval_infra.py` and `tests/test_fair_play_and_contract.py` covering mock spending cap abort, non-positive cap validation, live `results.json` watchdog interruption, LF endings across scripts/docs/eval/tests, secret regex scanning, LiteLLM YAML structure, and `bash -n` syntax validation.
- **Metrics:**
  - **Static analysis & script syntax:** `ruff check .` = 0 errors; `mypy .` = 0 errors (13 source files); `bash -n scripts/setup_vm.sh scripts/start_aistudio_proxy.sh` = exit `0`.
  - **Test suite (`pytest -v`):** **19/19 PASSED** in `38.38s`.
  - **Offline 2-run mock cost smoke (`python -m eval.runner --mode mock --runs 2 --max-cost-usd 5.0 --experiment-id phase1b-mock-cost-check`):** Exited `0`, printed `[cost] run 1/2:` & `[cost] run 2/2:` (`in=3200, cache=1650, out=345` per run; `8` trials, mean score `0.8250`, gate pass `75.0%`). Zero live tasks or paid API calls executed on this PC.
  - **PLE dry-run (`python -m eval.runner --mode ple --tasks data-center-site-model --runs 1 --max-cost-usd 5.0 --dry-run`):** Exited `0`, printed `max_cost_usd=$5.00` and planned `--no-export` command cleanly.
- **Decisions and why:**
  - Used a throwaway git branch (`local/flash-smoke`) + local AI Studio LiteLLM proxy (`scripts/litellm_aistudio.yaml`) in `RUNBOOK.md` rather than switching `main`'s `submission.yaml` to a `gemini/` local-only prefix, keeping `main` clean and ensuring `kit check` exercises the real `google-cloud/<id>` container egress path.
  - Terminated over-budget child processes with `proc.terminate()` on Windows vs. `SIGINT` on POSIX inside `_terminate_subprocess_gracefully` because Windows `SIGINT` broadcasts to the entire console group.
- **Blockers:**
  - Live `kit check` and `data-center-site-model` smoke run wait on the user's Ubuntu VM + `HF_TOKEN` + `GEMINI_API_KEY` + pushed GitHub repo URL.
- **Next step:** Stop here for Phase 1b and wait for `"go"` before executing live Ubuntu VM verification / Phase 1 model bake-off.

---

## 2026-11-19 — Phase 1b (Build Only): GitHub Codespaces Support & Hardened `.gitignore`

- **Date:** 2026-11-19
- **Phase:** Phase 1b (Build Only) — GitHub Codespaces Support
- **What was done:**
  - Created `.devcontainer/devcontainer.json` with Python `3.12` (`mcr.microsoft.com/devcontainers/python:1-3.12-bookworm`), official Docker CE Docker-in-Docker (`ghcr.io/devcontainers/features/docker-in-docker:2` with `"moby": false`, `"dockerDashComposeVersion": "v2"`), `uv` feature (`ghcr.io/devcontainers-extra/features/uv:1`), `hostRequirements` (`4` CPUs, `16gb` RAM, `32gb` storage), Codespaces `secrets` metadata (`HF_TOKEN`, `GEMINI_API_KEY`), and `postCreateCommand: "bash scripts/setup_codespace.sh"`.
  - Created `scripts/setup_codespace.sh` (idempotent setup installing `jq`, Python `3.11` & `3.12`, `harbor==0.20.0 --with websockets`, cloning `google-research/ple` outside the harness repo at `~/ple-workspace/ple`, syncing both `uv` environments, and authenticating `hf` when `$HF_TOKEN` is injected via Codespaces Secrets).
  - Hardened `.gitignore` against secrets/keys (`.env`, `.env.*`, `*.env`, `local.env`, `*.pem`, `*.key`, `*credentials*.json`, `*secret*.json`, `application_default_credentials.json`, `.secrets/`), logs (`logs/*`, `!logs/.gitkeep`, `*.log`, `runs/`, `jobs/`), and datasets/caches/weights (`tasks/`, `datasets/`, `data/`, `.cache/`, `.huggingface/`, `hf_cache/`, `ple/`, `ple-kit/`, `*.parquet`, `*.arrow`, `*.pt`, `*.safetensors`, `*.ckpt`), while preserving `!artifacts/` and `!artifacts/**`.
  - Updated `RUNBOOK.md` with **Option A — GitHub Codespaces (Recommended)** covering Codespaces Secrets (`HF_TOKEN`, `GEMINI_API_KEY`), creating a 4-core/16 GB Codespace, running `scripts/setup_codespace.sh`, launching the AI Studio proxy with `/tmp/ple-proxy.env`, running `kit check`, running `data-center-site-model` (`--runs 1 --max-cost-usd 5.0`), inspecting logs, and returning to `main` (while retaining standalone Ubuntu VM steps under **Option B**).
  - Added `test_devcontainer_json_and_codespace_script` and `test_gitignore_blocks_datasets_keys_logs_but_allows_artifacts` plus LF checks in `tests/test_fair_play_and_contract.py`.
- **Metrics:**
  - **Static analysis & contract suite:** `ruff check .` = 0 errors; `mypy .` = 0 errors (13 source files); `pytest tests/test_fair_play_and_contract.py -v` = `7/7 PASSED` in `1.21s` (including strict JSON parse, `bash -n`, LF endings, secret scan, and `git check-ignore` checks). Zero real tasks or paid API calls executed.
- **Decisions and why:**
  - Set `"moby": false` on `docker-in-docker:2` because `ple`'s `kit/stack.py` uses Docker Engine `com.docker.network.bridge.gateway_mode_ipv4=isolated` and requires Docker CE behavior.
  - Stored `google-research/ple` in `~/ple-workspace/ple` outside `/workspaces/strap` so `kit check` does not trigger nested competition-clone warnings, and used `!artifacts/` + `!artifacts/**` at the end of `.gitignore` so `kit check` never rejects deliverables under `artifacts/`.
- **Blockers:**
  - Live Codespace container launch, `kit check`, and `data-center-site-model` smoke run require opening the Codespace with `HF_TOKEN` & `GEMINI_API_KEY` set in GitHub Codespaces Secrets.
- **Next step:** Stop here (build only) and commit `.devcontainer/devcontainer.json`, `scripts/setup_codespace.sh`, `.gitignore`, `RUNBOOK.md`, tests, and `PROGRESS.md`.

---

## 2026-11-19 — Phase 1b (Build Only): Codespace Yarn APT Fix & Setup Hardening

- **Date:** 2026-11-19
- **Phase:** Phase 1b (Build Only) — Codespaces Dev Container Fix
- **What was done:**
  - Added `.devcontainer/Dockerfile` (`FROM mcr.microsoft.com/devcontainers/python:1-3.12-bookworm`, `RUN rm -f /etc/apt/sources.list.d/yarn.list`) to eliminate the expired Yarn APT GPG key failure (`NO_PUBKEY 62D54FD4003F6525`) that caused `apt-get update` (`exit 100`) to abort `docker-in-docker` feature installation.
  - Updated `.devcontainer/devcontainer.json` to use `"build": {"dockerfile": "Dockerfile"}` instead of `"image"`, preserving `hostRequirements` (`4` CPUs, `16gb` RAM, `32gb` disk), `features` (`docker-in-docker:2` with `moby: false`, `uv:1`), `secrets` (`HF_TOKEN`, `GEMINI_API_KEY`), `postCreateCommand`, `remoteUser`, and `customizations`.
  - Hardened `scripts/setup_codespace.sh` with a `fail()` helper and `ERR` trap, idempotent `$HOME/.local/bin` PATH updates in both current shell and `~/.bashrc`, official `uv` installation (`https://astral.sh/uv/install.sh`) if missing, and explicit failure checks on `uv`, `harbor`, `git clone`, `uv sync`, and `hf auth login`.
  - Updated `tests/test_fair_play_and_contract.py` to check `.devcontainer/Dockerfile` (contents and LF line endings), `devcontainer.json` `"build"` config, and `setup_codespace.sh` hardening + `bash -n` syntax.
- **Metrics:**
  - Offline checks (`ruff check .`, `mypy .`, and all 21 `pytest -v` tests) verified on `main` without touching `local/flash-smoke` or running live tasks.
- **Decisions and why:**
  - Removed `/etc/apt/sources.list.d/yarn.list` during image build before devcontainer Features execute rather than patching APT keys at runtime, because Yarn is unused by this Python/Docker harness.
- **Blockers:**
  - Rebuilding the Codespace after pushing `main` will confirm live Docker-in-Docker feature build cleanly.
- **Next step:** Push `main` when ready and open a Codespace to run `RUNBOOK.md` Option A (`kit check` + `data-center-site-model`).

---

## 2026-11-19 — Phase 1b (Build Only): OpenRouter + Gemini Fallback Proxy & Codespace Runner Fixes

- **Date:** 2026-11-19
- **Phase:** Phase 1b (Build Only) — Dev Proxy & Runner Fixes
- **What was done:**
  - Updated `scripts/litellm_aistudio.yaml`: routed `gemini-3.8-flash` and `gemini-3.8-flash-judge` primarily to OpenRouter's free tool-calling model (`openrouter/qwen/qwen3-coder:free` via `os.environ/OPENROUTER_API_KEY`) with `router_settings.fallbacks` / `context_window_fallbacks` to `gemini-fallback` (`gemini/gemini-2.5-flash` via `os.environ/GEMINI_API_KEY`), `num_retries: 4`, and `request_timeout: 180`.
  - Updated `scripts/start_aistudio_proxy.sh` to strip whitespace/newlines (`tr -d '[:space:]'`) from `OPENROUTER_API_KEY`, `GEMINI_API_KEY`, and `MODEL_PROXY_KEY` at startup, and exit `1` cleanly when neither provider key is set.
  - Added `OPENROUTER_API_KEY` to `.devcontainer/devcontainer.json` `secrets` metadata.
  - Updated `eval/runner.py`: added `detect_ple_kit_dir` (`PLE_KIT_DIR` override -> `/workspaces/ple-kit` -> `~/ple-workspace/ple` -> `../ple-kit`), stripped `VIRTUAL_ENV` via `_ple_subprocess_env` while always running `eval/run.py` (and POSIX `kit validate`) with `cwd=str(ple_kit_dir)`, and added `resolve_ple_run_out_root` so raw `eval/run.py` `--out` paths always stay outside the submission repository (defaulting to `~/.cache/plebench/runs` when `--out-dir` lies inside the repo).
  - Updated `RUNBOOK.md`, `tests/test_fair_play_and_contract.py`, and `tests/test_eval_infra.py` (adding priority, `VIRTUAL_ENV`-strip/`cwd`, external `--out`, and missing-key proxy tests).
- **Metrics:**
  - Verified offline via `ruff check .`, `mypy .`, full `pytest -v`, and `eval.runner --mode ple --tasks data-center-site-model --runs 1 --dry-run` on `main` (build only; zero live runs or API calls).
- **Decisions and why:**
  - Stripped `VIRTUAL_ENV` before `uv run` in `eval/runner.py` and placed raw `eval/run.py` `--out` directories outside `entry_dir` while preserving summary/JSONL logs under `logs/<experiment-id>/`, fixing both `No module named kit` and `eval/run.py` `--out ... is inside the submission` errors in Codespaces.
- **Blockers:**
  - Live proxy & `data-center-site-model` smoke run remain queued for Codespaces / Linux VM with user secrets.
- **Next step:** Push `main` and follow `RUNBOOK.md` Option A inside Codespaces.





