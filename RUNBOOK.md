# Local & Codespaces Smoke-Test Runbook (Phase 1b)

Step-by-step instructions to verify the harness with `kit check` and run **one** `dev_tune` task (`data-center-site-model`, programmatic `checks`, non-MCP, zero LLM judge cost) for **one** run via the free **Google AI Studio (`gemini-3.8-flash`)** route under the `$5.00` spending cap.

> **Important rules before running:**
> - **Never** commit API keys, tokens, `logs/`, `.huggingface/`, or dataset caches (`tasks/`, `datasets/`) to git.
> - Only `google-cloud/<id>` models are valid in competition submissions (`submission.yaml`). Both workflows below use a temporary branch `local/flash-smoke` so `main` stays clean.
> - `eval.runner` defaults to `--max-cost-usd 5.0` and aborts with exit code `3` if estimated spend exceeds `$5.00`. (With a free AI Studio tier key, actual billing is `$0`, while `eval.runner` still tracks theoretical list-price spend for Pareto analysis.)

---

## Option A — GitHub Codespaces (Recommended)

[`.devcontainer/devcontainer.json`](.devcontainer/devcontainer.json) provisions Python `3.12`, Docker Engine (Docker-in-Docker), `uv`, a **4-core / 16 GB RAM / 32 GB disk** host request, and automatically runs `bash scripts/setup_codespace.sh`.

### Prerequisites (In Your Browser)

1. **Hugging Face Dataset Access & Token:**
   - Visit [google/physical-engineerings-last-exam](https://huggingface.co/datasets/google/physical-engineerings-last-exam) and accept the dataset access terms.
   - Create a **Read** token at [huggingface.co/settings/tokens](https://huggingface.co/settings/tokens).
2. **Google AI Studio API Key:**
   - Create an API key at [aistudio.google.com/apikey](https://aistudio.google.com/apikey).
3. **Add Encrypted GitHub Codespaces Secrets (NEVER put keys in files):**
   - Go to **GitHub -> Settings -> Codespaces -> Secrets -> New secret**.
   - Create `HF_TOKEN` (your Hugging Face read token) and grant access to your repository (`Johnlocke0347/strap`).
   - Create `GEMINI_API_KEY` (your Google AI Studio key) and grant access to your repository (`Johnlocke0347/strap`).

### Step A.1 — Launch the Codespace and Verify Setup

1. On GitHub, open your repository (`Johnlocke0347/strap`) -> **Code -> Codespaces -> Create codespace on main**.
   - Confirm machine type shows **4 cores / 16 GB RAM** (matching `hostRequirements`).
2. Once the terminal opens and `postCreateCommand` finishes, verify Docker, setup state, and git clone depth (if shallow, unshallow so `kit check` does not warn):

```bash
HARNESS_DIR="$(pwd)"
bash scripts/setup_codespace.sh
docker info --format '{{.ServerVersion}} ({{.NCPU}} CPUs, {{.MemTotal}} bytes)'
git rev-parse --is-shallow-repository | grep -q true && git fetch --unshallow || true
```

Confirm the summary prints `HF_TOKEN: set (authenticated)` and `GEMINI_API_KEY: set` (without echoing values).

### Step A.2 — Start the Local AI Studio Proxy (Terminal 1)

`HF_TOKEN` and `GEMINI_API_KEY` are already injected into memory by Codespaces Secrets. Generate only an ephemeral local bearer secret (`MODEL_PROXY_KEY`) inside `/tmp/ple-proxy.env` (never inside the repository) and start the proxy:

```bash
printf "MODEL_PROXY_URL=http://localhost:4000\nMODEL_PROXY_KEY=%s\n" "$(openssl rand -hex 24)" > /tmp/ple-proxy.env
chmod 600 /tmp/ple-proxy.env
set -a && source /tmp/ple-proxy.env && set +a
bash scripts/start_aistudio_proxy.sh
```

Leave **Terminal 1** running. *(If AI Studio returns an unknown-model error for `gemini/gemini-3.8-flash`, check `OPEN_QUESTIONS.md` Section C.4 for the preview model slug.)*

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

Run `data-center-site-model` (`dev_tune`, `checks`, non-MCP, zero judge cost) with the `$5.00` spending cap:

```bash
cd "${HARNESS_DIR}"
uv run python -m eval.runner \
  --mode ple \
  --ple-kit-dir ~/ple-workspace/ple \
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
jq . "${HARNESS_DIR}/logs/flash-smoke-1/ple_run_1/results.json"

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
3. **Google AI Studio API Key:** Create a key at [aistudio.google.com/apikey](https://aistudio.google.com/apikey).
4. **Harness GitHub Repo URL:** Push this repository to GitHub (`https://github.com/Johnlocke0347/strap.git`).

### Step B.1 — Bootstrap the Ubuntu VM

Run `scripts/setup_vm.sh` once on the VM. It installs Docker Engine, `uv`, Python `3.11` & `3.12`, `harbor==0.20.0` (with `websockets`), clones `google-research/ple` and your harness repo side-by-side under `~/ple-workspace`, syncs both Python environments, and authenticates `hf`.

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
GEMINI_API_KEY=REPLACE_WITH_YOUR_AI_STUDIO_KEY
MODEL_PROXY_URL=http://localhost:4000
MODEL_PROXY_KEY=$(openssl rand -hex 24)
EOF
chmod 600 ~/ple-local.env
```

### Step B.3 — Start the Local AI Studio Proxy (Terminal 1)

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
  --ple-kit-dir ../ple \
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
jq . ~/ple-workspace/ple-agent-harness/logs/flash-smoke-1/ple_run_1/results.json

cd ~/ple-workspace/ple-agent-harness
git checkout -- submission.yaml
git checkout main
git branch -D local/flash-smoke
```
