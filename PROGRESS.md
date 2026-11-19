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
