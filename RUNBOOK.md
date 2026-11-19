# Local VM Smoke-Test Runbook (Phase 1b)

Exact step-by-step commands for a beginner on a fresh **Ubuntu 22.04 / 24.04 VM** to set up the PLE environment, route local calls through the free **Google AI Studio (`gemini-3.8-flash`)** proxy, run `kit check`, run **one** `dev_tune` task for **one** run under the `$5.00` spending cap, and inspect cost and score from the logs.

> **Important rules before running:**
> - **Never** commit `~/ple-local.env`, API keys, or `logs/` to git.
> - Only `google-cloud/<id>` models are valid in competition submissions (`submission.yaml`). Steps 4–8 use a temporary git branch `local/flash-smoke` so `main` stays clean.
> - `eval.runner` defaults to `--max-cost-usd 5.0` and aborts automatically with exit code `3` if estimated spend exceeds `$5.00`. (With a free AI Studio tier key, actual billing is `$0`, while `eval.runner` still estimates theoretical list-price spend for Pareto tracking.)

---

## Prerequisites (Do These in Your Browser First)

1. **Ubuntu VM:** Fresh Ubuntu 22.04/24.04 VM with `sudo`, Docker support, ~30 GB free disk, and outbound HTTPS.
2. **Hugging Face Token & Dataset Terms:**
   - Visit [google/physical-engineerings-last-exam](https://huggingface.co/datasets/google/physical-engineerings-last-exam) and accept the dataset access terms.
   - Create a **Read** token at [huggingface.co/settings/tokens](https://huggingface.co/settings/tokens) (`hf_...`).
3. **Google AI Studio API Key:** Create a key at [aistudio.google.com/apikey](https://aistudio.google.com/apikey).
4. **Harness GitHub Repo URL:** Push this repository to GitHub so the VM can clone it (`https://github.com/<you>/<your-harness-repo>.git`).

---

## Step 1 — Bootstrap the Ubuntu VM

Run `scripts/setup_vm.sh` once on the VM. It installs Docker Engine, `uv`, Python `3.11` & `3.12`, `harbor==0.20.0` (with `websockets`), clones `google-research/ple` and your harness repo side-by-side under `~/ple-workspace`, syncs both Python environments, and authenticates `hf`.

```bash
export HF_TOKEN="hf_<your_read_token>"
export HARNESS_REPO_URL="https://github.com/<your-username>/<your-harness-repo>.git"

mkdir -p ~/ple-workspace
git clone "$HARNESS_REPO_URL" ~/ple-workspace/ple-agent-harness
bash ~/ple-workspace/ple-agent-harness/scripts/setup_vm.sh
```

If `setup_vm.sh` added your user to the `docker` group, refresh your shell group before running Docker:

```bash
newgrp docker
docker ps
```

---

## Step 2 — Create Your Out-of-Repo Env File (`~/ple-local.env`)

Store secrets outside the git repository so they can never be committed or staged into a submission bundle:

```bash
cat > ~/ple-local.env <<EOF
HF_TOKEN=hf_<your_read_token>
GEMINI_API_KEY=REPLACE_WITH_YOUR_AI_STUDIO_KEY
MODEL_PROXY_URL=http://localhost:4000
MODEL_PROXY_KEY=$(openssl rand -hex 24)
EOF
chmod 600 ~/ple-local.env
```

---

## Step 3 — Start the Local AI Studio Proxy (Terminal 1)

Open **Terminal 1** and start the LiteLLM proxy (`scripts/start_aistudio_proxy.sh` loads `scripts/litellm_aistudio.yaml` and maps `gemini-3.8-flash` and `gemini-3.8-flash-judge` to `gemini/gemini-3.8-flash` using `GEMINI_API_KEY`):

```bash
set -a && source ~/ple-local.env && set +a
bash ~/ple-workspace/ple-agent-harness/scripts/start_aistudio_proxy.sh
```

Leave Terminal 1 running. In **Terminal 2**, verify the proxy responds:

```bash
set -a && source ~/ple-local.env && set +a
curl -fsSL http://localhost:4000/v1/models \
  -H "Authorization: Bearer ${MODEL_PROXY_KEY}" | jq .
```

*(If AI Studio returns an unknown-model error for `gemini/gemini-3.8-flash`, check `OPEN_QUESTIONS.md` Section C.4 for the exact preview model slug.)*

---

## Step 4 — Switch to a Temporary Local Branch (`local/flash-smoke`)

On **Terminal 2**, switch `submission.yaml` on a throwaway branch to `google-cloud/gemini-3.8-flash` so `main` retains its provisional `model_api` while `kit check` exercises the real `google-cloud/<id>` egress-proxy container pipeline:

```bash
cd ~/ple-workspace/ple-agent-harness
set -a && source ~/ple-local.env && set +a
git checkout -b local/flash-smoke
sed -i 's|^model_api: .*|model_api: google-cloud/gemini-3.8-flash|' submission.yaml
git diff submission.yaml
```

---

## Step 5 — Run `kit check` (Container Build + Smoke + MCP + Cancel Test)

Build the submission bundle & Docker serve image, verify protocol handshake, and run the official smoke, MCP, and cancel tests:

```bash
cd ~/ple-workspace/ple
uv run python -m kit check ../ple-agent-harness --env-file ~/ple-local.env --cancel-test
```

Confirm all container, model, smoke, MCP, and cancel checks pass. *(Note: `artifacts/` is still empty during Phase 1b, so `kit check` may remind you that the 29 dev-task artifacts have not been exported yet—that is expected until Phase 1/7 full dev runs.)*

---

## Step 6 — Run ONE `dev_tune` Task (`data-center-site-model`) for ONE Run

`data-center-site-model` is in the `dev_tune` split (not `HELD_OUT_TASKS`), uses programmatic checks (`grading: checks`, so there is **no** LLM judge call), and needs no external MCP server.

Run exactly one trial with the `$5.00` spending cap active:

```bash
cd ~/ple-workspace/ple-agent-harness
uv run python -m eval.runner \
  --mode ple \
  --ple-kit-dir ../ple \
  --tasks data-center-site-model \
  --runs 1 \
  --max-cost-usd 5.0 \
  --env-file ~/ple-local.env \
  --experiment-id flash-smoke-1 \
  --phase phase1b-smoke
```

While running:
- `eval.runner` polls `logs/flash-smoke-1/ple_run_1/results.json` every `5` seconds (`--budget-poll-sec 5`) and immediately interrupts `eval/run.py` if cumulative estimated cost exceeds `--max-cost-usd 5.0` (exiting with status `3`).
- `--no-export` is kept on by default so `artifacts/` is not modified during smoke runs.
- Expect a per-run cost summary line in stdout formatted like:
  `[cost] run 1/1: run=$... cumulative=$... / cap=$5.00 (in=..., cache=..., out=...)`

---

## Step 7 — Read Cost, Tokens, Gate Pass, and Score from Logs

Inspect the Markdown summary, per-trial JSONL record, and raw PLE kit `results.json`:

```bash
cat ~/ple-workspace/ple-agent-harness/logs/flash-smoke-1/summary.md
jq . ~/ple-workspace/ple-agent-harness/logs/flash-smoke-1/trials.jsonl
jq . ~/ple-workspace/ple-agent-harness/logs/flash-smoke-1/ple_run_1/results.json
```

Key fields to record:
- From `trials.jsonl`: `score`, `gate_pass`, `status`, `input_tokens`, `cache_read_tokens`, `output_tokens`, `total_tokens`, `cost_usd`, `cost_is_estimated`, `wall_time_sec`, `tool_calls_total`, `turns`.
- From `results.json`: `score`, `tasks[0].reward`, `tasks[0].measured`, `tasks[0].seconds`, `tasks[0].tokens.{input, cache, output}`.

---

## Step 8 — Return to Clean `main` and Stop the Proxy

Discard the throwaway branch so your working tree is spotless again, and stop the LiteLLM proxy in Terminal 1 (`Ctrl-C`):

```bash
cd ~/ple-workspace/ple-agent-harness
git checkout -- submission.yaml
git checkout main
git branch -D local/flash-smoke
```
