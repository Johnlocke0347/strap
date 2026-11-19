# Local & Codespaces Smoke-Test Runbook (Phase 1b)

Step-by-step instructions to verify the harness with `kit check` and run **one** `dev_tune` task (`data-center-site-model`, programmatic `checks`, non-MCP, zero LLM judge cost) for **one** run via the free dev proxy route (**OpenRouter** `openrouter/qwen/qwen3-coder:free` primary with automatic fallback to **Google AI Studio** `gemini/gemini-2.5-flash`) under the `$5.00` spending cap.

> **Important rules before running:**
> - **Never** commit API keys, tokens, `logs/`, `.huggingface/`, or dataset caches (`tasks/`, `datasets/`) to git.
> - Only `google-cloud/<id>` models are valid in competition submissions (`submission.yaml`). Both workflows below use a temporary branch `local/flash-smoke` so `main` stays clean.
> - `eval.runner` defaults to `--max-cost-usd 5.0` and aborts with exit code `3` if estimated spend exceeds `$5.00`.

---

## Option A — GitHub Codespaces (Recommended)

[`.devcontainer/devcontainer.json`](.devcontainer/devcontainer.json) provisions Python `3.12`, Docker Engine (Docker-in-Docker), `uv`, a **4-core / 16 GB RAM / 32 GB disk** host request, and automatically runs `bash scripts/setup_codespace.sh`.

### Prerequisites (In Your Browser)

1. **Hugging Face Dataset Access & Token:**
   - Visit [google/physical-engineerings-last-exam](https://huggingface.co/datasets/google/physical-engineerings-last-exam) and accept the dataset access terms.
   - Create a **Read** token at [huggingface.co/settings/tokens](https://huggingface.co/settings/tokens).
2. **Free-Tier Model Provider Keys (at least one, ideally both):**
   - **OpenRouter API Key (Primary):** Create an API key at [openrouter.ai/keys](https://openrouter.ai/keys) (`OPENROUTER_API_KEY`).
   - **Google AI Studio API Key (Fallback):** Create an API key at [aistudio.google.com/apikey](https://aistudio.google.com/apikey) (`GEMINI_API_KEY`).
3. **Add Encrypted GitHub Codespaces Secrets (NEVER put keys in files):**
   - Go to **GitHub -> Settings -> Codespaces -> Secrets -> New secret**.
   - Create `HF_TOKEN`, `OPENROUTER_API_KEY`, and `GEMINI_API_KEY`, and grant access to `Johnlocke0347/strap`.

### Step A.1 — Launch the Codespace and Verify Setup

1. On GitHub, open `Johnlocke0347/strap` -> **Code -> Codespaces -> Create codespace on main**.
   - Confirm machine type shows **4 cores / 16 GB RAM** (matching `hostRequirements`).
2. Once the terminal opens and `postCreateCommand` finishes, verify Docker, setup state, and git clone depth (if shallow, unshallow so `kit check` does not warn):

```bash
HARNESS_DIR="$(pwd)"
bash scripts/setup_codespace.sh
docker info --format '{{.ServerVersion}} ({{.NCPU}} CPUs, {{.MemTotal}} bytes)'
git rev-parse --is-shallow-repository | grep -q true && git fetch --unshallow || true
```

Confirm the summary prints `HF_TOKEN: set (authenticated)` (and `GEMINI_API_KEY` / `OPENROUTER_API_KEY` injected in env).

### Step A.2 — Start the Dev LiteLLM Proxy (Terminal 1)

`scripts/litellm_aistudio.yaml` routes `gemini-3.8-flash` and `gemini-3.8-flash-judge` primarily to OpenRouter (`openrouter/qwen/qwen3-coder:free`) with automatic fallback to `gemini/gemini-2.5-flash` (`num_retries: 4`, `request_timeout: 180`). `scripts/start_aistudio_proxy.sh` strips whitespace/newlines from `OPENROUTER_API_KEY`, `GEMINI_API_KEY`, and `MODEL_PROXY_KEY` at startup and exits with an error if neither provider key is set.

`HF_TOKEN`, `OPENROUTER_API_KEY`, and `GEMINI_API_KEY` are already in memory from Codespaces Secrets. Generate only an ephemeral local bearer secret (`MODEL_PROXY_KEY`) in `/tmp/ple-proxy.env` (outside the repository) and start the proxy:

```bash
printf "MODEL_PROXY_URL=http://localhost:4000\nMODEL_PROXY_KEY=%s\n" "$(openssl rand -hex 24)" > /tmp/ple-proxy.env
chmod 600 /tmp/ple-proxy.env
set -a && source /tmp/ple-proxy.env && set +a
bash scripts/start_aistudio_proxy.sh
```

Leave **Terminal 1** running.

### Step A.3 — Verify Proxy & Switch to `local/flash-smoke` (Terminal 2)

Open a second terminal inside the Codespace:

```bash
HARNESS_DIR="$(pwd)"
set -a && source /tmp/ple-proxy.env && set +a
curl -fsSL http://localhost:4000/v1/models \
  -H "Authorization: Bearer ${MODEL_PROXY_KEY}" | jq .

git checkout -b local/flash-smoke
sed -i 's|^model_api: .*|model_api: google-cloud/gemini-3.8-flash|' submission.yaml
git diff submission.yaml
```

### Step A.4 — Run `kit check`

From the sibling PLE checkout (`~/ple-workspace/ple`), build the serve image and run the smoke, MCP, and cancel checks:

```bash
cd ~/ple-workspace/ple
uv run python -m kit check "${HARNESS_DIR}" --env-file /tmp/ple-proxy.env --cancel-test
```

Confirm container, model, smoke, MCP, and cancel checks pass. *(Empty `artifacts/` notes are expected during Phase 1b before full dev runs.)*

### Step A.5 — Run ONE Tiny Task (`data-center-site-model`) for 1 Run

`eval.runner` auto-detects the PLE kit path (`PLE_KIT_DIR`, `/workspaces/ple-kit`, `~/ple-workspace/ple`, or `../ple-kit`), strips `VIRTUAL_ENV` when invoking `uv run` inside the PLE kit directory, and keeps raw `eval/run.py` `--out` directories outside the repository (`~/.cache/plebench/runs/...` by default):

```bash
cd "${HARNESS_DIR}"
uv run python -m eval.runner \
  --mode ple \
  --tasks data-center-site-model \
  --runs 1 \
  --max-cost-usd 5.0 \
  --env-file /tmp/ple-proxy.env \
  --experiment-id flash-smoke-1 \
  --phase phase1b-smoke
```

Expect a per-run cost line like:
`[cost] run 1/1: run=$... cumulative=$... / cap=$5.00 (in=..., cache=..., out=...)`

### Step A.6 — Read Cost & Score from Logs, Then Clean Up

```bash
cat "${HARNESS_DIR}/logs/flash-smoke-1/summary.md"
jq . "${HARNESS_DIR}/logs/flash-smoke-1/trials.jsonl"
jq . ~/.cache/plebench/runs/flash-smoke-1/ple_run_1/results.json

cd "${HARNESS_DIR}"
git checkout -- submission.yaml
git checkout main
git branch -D local/flash-smoke
rm -f /tmp/ple-proxy.env
```

Press `Ctrl-C` in **Terminal 1** to stop the LiteLLM proxy. Keep `.gitignore` intact (`logs/`, `.env`, `tasks/`, `.huggingface/` remain untracked).

---

## Option B — Standalone Ubuntu VM

Exact copy-paste commands if you run on your own fresh **Ubuntu 22.04 / 24.04 VM** instead of GitHub Codespaces.

### Prerequisites (In Your Browser)

1. **Ubuntu VM:** Fresh Ubuntu 22.04/24.04 VM with `sudo`, Docker support, ~30 GB free disk, and outbound HTTPS.
2. **Hugging Face Token & Dataset Terms:**
   - Visit [google/physical-engineerings-last-exam](https://huggingface.co/datasets/google/physical-engineerings-last-exam) and accept the dataset access terms.
   - Create a **Read** token at [huggingface.co/settings/tokens](https://huggingface.co/settings/tokens) (`hf_...`).
3. **Free-Tier Provider Keys (at least one, ideally both):**
   - `OPENROUTER_API_KEY` at [openrouter.ai/keys](https://openrouter.ai/keys) (primary)
   - `GEMINI_API_KEY` at [aistudio.google.com/apikey](https://aistudio.google.com/apikey) (fallback)
4. **Harness GitHub Repo URL:** Push this repository to GitHub (`https://github.com/Johnlocke0347/strap.git`).

### Step B.1 — Bootstrap the Ubuntu VM

```bash
export HF_TOKEN="hf_<your_read_token>"
export HARNESS_REPO_URL="https://github.com/Johnlocke0347/strap.git"

mkdir -p ~/ple-workspace
git clone "$HARNESS_REPO_URL" ~/ple-workspace/ple-agent-harness
bash ~/ple-workspace/ple-agent-harness/scripts/setup_vm.sh
```

If `setup_vm.sh` added your user to the `docker` group, refresh your shell group before running Docker:

```bash
newgrp docker
docker ps
```

### Step B.2 — Create Your Out-of-Repo Env File (`~/ple-local.env`)

Store secrets outside the git repository so they can never be committed or staged into a submission bundle:

```bash
cat > ~/ple-local.env <<EOF
HF_TOKEN=hf_<your_read_token>
OPENROUTER_API_KEY=REPLACE_WITH_YOUR_OPENROUTER_KEY
GEMINI_API_KEY=REPLACE_WITH_YOUR_AI_STUDIO_KEY
MODEL_PROXY_URL=http://localhost:4000
MODEL_PROXY_KEY=$(openssl rand -hex 24)
EOF
chmod 600 ~/ple-local.env
```

### Step B.3 — Start the Dev LiteLLM Proxy (Terminal 1)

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

### Step B.4 — Switch to `local/flash-smoke` and Run `kit check` (Terminal 2)

```bash
cd ~/ple-workspace/ple-agent-harness
set -a && source ~/ple-local.env && set +a
git checkout -b local/flash-smoke
sed -i 's|^model_api: .*|model_api: google-cloud/gemini-3.8-flash|' submission.yaml
git diff submission.yaml

cd ~/ple-workspace/ple
uv run python -m kit check ../ple-agent-harness --env-file ~/ple-local.env --cancel-test
```

### Step B.5 — Run ONE `dev_tune` Task (`data-center-site-model`) for ONE Run

```bash
cd ~/ple-workspace/ple-agent-harness
uv run python -m eval.runner \
  --mode ple \
  --tasks data-center-site-model \
  --runs 1 \
  --max-cost-usd 5.0 \
  --env-file ~/ple-local.env \
  --experiment-id flash-smoke-1 \
  --phase phase1b-smoke
```

### Step B.6 — Read Logs and Return to Clean `main`

```bash
cat ~/ple-workspace/ple-agent-harness/logs/flash-smoke-1/summary.md
jq . ~/ple-workspace/ple-agent-harness/logs/flash-smoke-1/trials.jsonl
jq . ~/.cache/plebench/runs/flash-smoke-1/ple_run_1/results.json

cd ~/ple-workspace/ple-agent-harness
git checkout -- submission.yaml
git checkout main
git branch -D local/flash-smoke
```
