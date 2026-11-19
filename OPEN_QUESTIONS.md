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
