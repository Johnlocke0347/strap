# Open Questions & Prerequisites Before Phase 1

Items in **Section A** could not be directly verified from static HTML/search results (Kaggle pages are JS-rendered / auth-gated) and should be checked directly on Kaggle. Items in **Section B** are infrastructure, budget, and governance decisions required from you before starting Phase 1.

---

## A. Unverified Competition Details to Confirm on Kaggle

1. **Exact Stage 2 Cost Calculation & Official Model Pricing Table**
   - `arXiv:2610.30537` and `ple-bench.com` report cost per task "at list prices", and Kaggle mentions ranking on the Stage 2 performance-cost Pareto frontier.
   - **Check on Kaggle (Overview / Evaluation tabs):**
     - What exact per-million token prices (input, cached-input read, cache write, output) are used to compute Stage 2 cost for each of the `google-cloud/<id>` models?
     - Is Pareto cost averaged over all 168 hidden runs (`56 × 3`), and does it exclude organizer-side LLM judge costs?

2. **Exact List of Eligible `google-cloud/<id>` Models**
   - `google-research/ple` (`kit/models.py` and `ple-bench.com/competition/guide`) lists **8** `google-cloud/<id>` models: `gemini-4-argon`, `gemini-3.8-flash`, `gemini-3.1-pro-preview`, `claude-opus-5-5`, `gpt-oss-120b`, `glm-5.2`, `gemma-4-26b`, `llama-4-maverick`.
   - `ple-bench.com/leaderboard` also displays `Gemini 4 Carbon` and `Gemini 4 Hydrogen` on the benchmark leaderboard.
   - **Check on Kaggle:** Confirm whether ONLY those 8 models in `kit/models.py` are permitted for Kaggle entries, or if any newer models (e.g., `Gemini 4 Carbon` / `Hydrogen`) were added to the competition gateway.

3. **Kaggle Submission Mechanics, Quotas, & Visibility Rules**
   - `google-research/ple/docs/rules.md` states submission mechanics will be posted on `ple-bench.com` / Kaggle.
   - **Check on Kaggle (Rules / Overview / Submit tabs):**
     - How many submissions / GitHub commit links can a team submit, and how is the final Stage 1/Stage 2 submission selected?
     - Must the GitHub repository be **public** by the January 5, 2027 deadline (or only after Stage 1 / for prize verification)?
     - Are there team-size caps, country/affiliation restrictions, or multiple-account rules we should account for?
     - What are the exact Kaggle Writeup attachment rules for the 3 required figures and GitHub commit hash field?

4. **Pareto Frontier Ranking Edge Cases**
   - **Check on Kaggle (Overview / Prizes / Rules tabs):** Confirm how "top 3 by mean hidden-test score among entries on the performance-cost Pareto frontier" handles near-ties or epsilon dominance (if any), and confirm the exact date/time (UTC) of the January 5, 2027 deadline.

---

## B. Infrastructure, Budget & Decisions Needed Before Phase 1 (`"go"`)

1. **Docker / Harbor Evaluation Host (BLOCKER for Phase 1)**
   - **Observed local machine state:** Windows 10 Pro, 4-core i7-4790, **8 GB total RAM (1.2 GB free)**, `C:` **8.8 GB free**, `D:` **190.7 GB free**, **no Docker**, **no WSL2 Linux distro**.
   - **Official `eval/run.py` requirement:** Linux (or WSL2 on Windows) + Docker with **≥6 CPUs**, **≥16.25 GB RAM** (largest dev task + serve/egress stack), and **~40–60 GB free disk** (base images + 17 GB MCP world images).
   - **Question:** Where will we run Docker/Harbor evaluations (`kit check` and `eval/run.py`)? Do you have a Linux server or GCP VM (recommended: e.g., `n2-standard-8` or `e2-standard-16` with 32–64 GB RAM and 200 GB SSD) we should use, or another workstation?

2. **Hugging Face Gated Dataset Token (`HF_TOKEN`) (BLOCKER for Phase 1)**
   - The 29 dev tasks live in `google/physical-engineerings-last-exam` with `gated: auto` terms requiring explicit acceptance on Hugging Face.
   - **Question:** Have you accepted the dataset terms on Hugging Face and created a read `HF_TOKEN`?

3. **Google Cloud `VERTEXAI_PROJECT`, Judge Access, & API Budget (BLOCKER for Phase 1)**
   - Running `google-cloud/<id>` models locally uses `kit/model_proxy` billed to your own `VERTEXAI_PROJECT` (plus `claude-opus-5-5-judge` for the 17 rubric/checks-judge dev tasks).
   - Based on published per-task costs (`ple-bench.com/leaderboard`), 1 full 29-task × 3-run dev sweep (87 trials) is roughly ~\$1,300–\$1,500 on `claude-opus-5-5`, ~\$700 on `gemini-4-argon`, or ~\$225 on `gemini-3.8-flash`.
   - **Question:**
     - What is our available GCP/API budget across Phases 1–7?
     - In Phase 1 model comparison, do you want to screen contenders (`opus-5-5`, `argon`, `3.8-flash`) on a smaller stratified dev-tune subset first (e.g., 8–10 tasks × 3 runs) before running the full 29 × 3 baseline on the chosen model?
     - Confirm we have Vertex AI quota enabled for `claude-opus-5-5` (needed both as candidate and as `claude-opus-5-5-judge`).

4. **Open-Source License Selection**
   - Competition rules require `Apache-2.0` or `MIT` at repo root.
   - **Question:** Confirm `Apache-2.0` (matches `google-research/ple`) or `MIT`?

5. **Approval of `PLAN.md` & Locked Held-Out Split**
   - **Question:** Do you approve the 7-phase plan, the Week-3 (Dec 9) fallback gate, and the locked 6-task stratified held-out split (`seed=20261119`: `wind-diaphragm-shear`, `frame-extension-method`, `division-26-specifications`, `cooling-water-flush-plan`, `fill-compaction-acceptance`, `solar-witness-test-package`)?

---

## C. Phase 1 Deferred Runtime Checks (Need Dataset / Linux VM / API Keys)

Phase 1 (Build Only) built and offline-verified the harness, eval runner, and logging pipeline using local mock tasks, leaving these runtime checks deferred until Linux/Docker + `HF_TOKEN` + `MODEL_PROXY_*` are provisioned:

1. **Exact `paper_score.py` `grade.json` / `test-stdout.txt` Output Schema (Needs Gated HF Dataset)**
   - `eval/verifier_parser.py` checks standard gate fields (`gate_pass`, `hard_gate_pass`, `all_hard_passed`, `G`, `hard_failed`, item-level `items[].G`) in `grade.json` and `test-stdout.txt`.
   - Once `HF_TOKEN` is available, inspect `tests/paper_score.py` and one real verifier output on a dev-tune task to confirm exact field names written to `verifier/grade.json` / `verifier/test-stdout.txt`.

2. **Full Container Build, Smoke, MCP & Cancel Check (`kit check --cancel-test --rebuild`) (Needs Linux/WSL2 Docker)**
   - On Windows, `python -m kit validate` cannot import `d:\ple-kit\kit\build.py` because `kit/build.py` imports POSIX-only `fcntl`; we verified `submission.yaml` directly via official `kit.spec.load()`.
   - Run full `uv run python -m kit check <entry> --cancel-test --rebuild` on the Linux eval VM once Docker + `MODEL_PROXY_URL`/`MODEL_PROXY_KEY` are configured.

3. **Real 3-Run Baseline Comparison Across Sponsored Models (Needs `VERTEXAI_PROJECT` / API Budget)**
   - `submission.yaml` currently sets `model_api: google-cloud/claude-opus-5-5` as a provisional placeholder.
   - Once the Linux VM and Vertex AI proxy are active, run `python -m eval.runner --mode ple --split dev_tune --runs 3` across the candidate models (`claude-opus-5-5`, `gemini-4-argon`, `gemini-3.8-flash`), populate the comparison table, and lock **ONE** `google-cloud/<id>` model for the entry before starting Phase 2 failure analysis.

4. **Local-Dev Model Configuration vs. `submission.yaml`'s `google-cloud/<id>` Contract**
   - **Why configuration differs locally:** Competition submissions must declare `model_api: google-cloud/<id>` in `submission.yaml` with zero embedded API keys. Both `kit check` and `eval/run.py` extract `<id>` into `MODEL_NAME` and send container egress traffic to `MODEL_PROXY_URL` authenticated with `MODEL_PROXY_KEY`. In official evaluation, Google's gateway routes `<id>` to Vertex AI; locally, `ple/kit/model_proxy/start.sh` expects Vertex AI (`VERTEXAI_PROJECT` + ADC billing).
   - **Three supported local-dev model configuration paths (never commit keys or temporary `submission.yaml` overrides to `main`):**
     1. *Recommended — AI Studio LiteLLM proxy on a temporary branch (`RUNBOOK.md` + `scripts/start_aistudio_proxy.sh`):* Keep a `google-cloud/<id>` declaration on a throwaway git branch (e.g., `local/flash-smoke` with `model_api: google-cloud/gemini-3.8-flash`) and point `MODEL_PROXY_URL=http://localhost:4000` at `scripts/start_aistudio_proxy.sh` (`scripts/litellm_aistudio.yaml`), which maps `gemini-3.8-flash` (and `gemini-3.8-flash-judge`) to `gemini/gemini-3.8-flash` via your out-of-repo `GEMINI_API_KEY`. This tests the exact container egress proxy and passes full `kit check` mechanics without Vertex AI billing.
     2. *Direct local-only provider prefix (`gemini/<model>`, `openai/<model>`, `anthropic/<model>`):* Temporarily set `model_api: gemini/<model>` and supply `GEMINI_API_KEY` via environment or `--env-file`. Per `ple/docs/models.md`, `kit check` and `eval/run.py` open egress directly to `generativelanguage.googleapis.com` with no `MODEL_PROXY_URL` needed, **but** `kit check` marks the entry local-only and never reports `ready to submit`.
     3. *Custom OpenAI-compatible endpoint (`openai-compatible/<model>` + `--model-base-url`):* For local vLLM/SGLang or custom proxies (`--model-base-url http://host.docker.internal:...`), keeping URLs/keys out of git; also strictly local-only and rejected for submission.
   - **Questions to verify on first VM smoke run:**
     - Confirm that AI Studio's free tier recognizes the exact model slug `gemini/gemini-3.8-flash` in `scripts/litellm_aistudio.yaml` (and whether free-tier RPM/TPM limits trigger frequent HTTP `429` backoffs on large multi-file PLE tasks).
     - Confirm before full `dev_tune` evaluation how judge models will be billed/routed: `data-center-site-model` (`grading: checks`) needs **no** LLM judge call, whereas `rubric` / `checks-judge` tasks invoke `claude-opus-5-5-judge` via `MODEL_PROXY_URL` unless pointed at Vertex AI or mapped locally in LiteLLM.


