# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Tool-calling harness for any OpenAI-compatible model endpoint.

Connects to `MODEL_BASE_URL` using `MODEL_API_KEY` and `MODEL_NAME`. The model
works in the task container through four built-in tools (`bash`, `read_file`,
`write_file`, `edit_file`) plus the task's own MCP tools, and finishes when it
provides a complete answer without calling a tool. That answer becomes the final
message. Calls go to the Chat Completions API, or to the Responses API for
OpenAI's GPT-6 models (`RESPONSES_MODELS`).

Optional environment variables: `MAX_OUTPUT_TOKENS` (default `32000`),
`COMPACT_AT_TOKENS` (default `150000`), `REASONING_EFFORT` (default `max`
for Claude, GLM, GPT-6 and DeepSeek-V4, `high` for other models),
`LENGTH_RECOVERY` (default `1`), `COT_DISCIPLINE` (default `1`),
`CONVERGENCE_GUARD` (default `1`), `VISION_READ` (default `1`),
`EXIT_AUDIT` (default `1`), `EXIT_INVENTORY` (default `1`), `VERIFY_LOOP` (default
`0`), `SUBMIT_SMOKE` (default `1`), and `MAX_AGENT_TURNS` (default `120`).
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import posixpath
import re
import shlex
import sys
import time
import types
from typing import Any

import openai
import taskbridge

MODEL = os.environ.get("MODEL_NAME", "")
# The model's highest reasoning level: max for Claude, GLM, GPT-6 and
# DeepSeek-V4, high for the others (Gemini refuses max). REASONING_EFFORT
# overrides it.
MAX_EFFORT_MODELS = ("claude", "glm", "gpt-6", "deepseek-v4")
EFFORT = os.environ.get("REASONING_EFFORT") or (
    "max" if any(m in MODEL.lower() for m in MAX_EFFORT_MODELS) else "high"
)
# OpenAI's GPT-6 models only support function tools combined with
# reasoning_effort on the Responses API. Other models also switch to
# /v1/responses if /v1/chat/completions returns a 400 directing them there.
RESPONSES_MODELS = ("gpt-6",)
RESPONSES_ONLY = re.compile(
    r"/v1/responses|not supported.{0,80} in /v1/chat/completions"
)
# Claude reuses a cached prompt prefix only where a request marks one
# (marked()); other models cache on their own.
CACHE_MARK = "claude" in MODEL.lower()
COMPACT_AT_TOKENS = int(os.environ.get("COMPACT_AT_TOKENS", "150000"))
TOOL_RESULT_CHARS = 30_000
# MCP tools are offered as functions up to this many characters of JSON in all
DIRECT_MCP_CHARS = 40_000
# functions one request may offer (OpenAI's limit), the built-in four included
MAX_TOOLS = 128
KEEP_RECENT_RESULTS = 12
FINISH_MARGIN_SEC = 180
RETRY_WAITS = (5, 15, 30, 60, 120)
# How endpoints word an error saying the conversation no longer fits (xAI's:
# "maximum prompt length is N but the request contains M tokens"). OpenAI's
# error for too many tools ("'tools': array too long") does not match.
CONTEXT_FULL = re.compile(
    r"context.?(length|window|size|limit)|maximum context|too many"
    r" tokens|prompt is too long|maximum prompt length"
    r"|(input|prompt|request|messages?)\b[^.]{0,40}(too long|exceed)"
    r"|exceed[^.]{0,40}(token|context)",
    re.I,
)
# The context window and the prompt's share of it, as vLLM, OpenAI, Anthropic,
# Gemini and xAI word them in such an error.
WINDOW_RE = re.compile(
    r"maximum context length (?:is |of )?(\d+)"
    r"|context (?:window|length|size)(?: limit)?(?: is| of)? (\d+)"
    r"|tokens? > (\d+) maximum|maximum number of tokens allowed \((\d+)\)"
    r"|maximum prompt length is (\d+)",
    re.I,
)
PROMPT_RE = re.compile(
    r"(\d+) input tokens|(\d+) in the messages|prompt is too long: (\d+)"
    r"|input token count \((\d+)\)|request contains (\d+) tokens",
    re.I,
)
MIN_OUTPUT = 1024  # the fewest output tokens to ask for
# characters an unread tool result keeps, however full the context
UNREAD_KEEP = 600
# tokens left free in the window, since tokenizers count a little differently
CONTEXT_MARGIN = 1024
# How endpoints word an error refusing a parameter or value outright, unlike one
# that names a smaller maximum.
UNSUPPORTED = re.compile(
    r"unsupported|unrecogni[sz]ed|unknown|not supported|does not support|not"
    r" (allowed|permitted)"
    r"|extra (inputs|fields)|unexpected",
    re.I,
)
# The standard fields of a streamed tool call, of its function, and of a reply's
# delta. Any other field an endpoint sends goes back with the message: Gemini
# refuses a tool call without its thought signature, which comes in the call's
# extra_content.
CALL_FIELDS = {"index", "id", "type", "function"}
FUNCTION_FIELDS = {"name", "arguments"}
DELTA_FIELDS = {
    "role",
    "content",
    "tool_calls",
    "function_call",
    "refusal",
    "audio",
    "annotations",
    "reasoning_content",
    "reasoning",
}

client = openai.AsyncOpenAI(
    base_url=os.environ.get("MODEL_BASE_URL"),
    api_key=os.environ.get("MODEL_API_KEY") or "none",
    max_retries=0,
    timeout=900,
)

SYSTEM = """You are an expert engineer working on a task in a Linux container. Your tools act inside it: bash (it \
starts in {workdir}), read_file, write_file and edit_file. The container has no internet access.{mcp}

How to work:
- Read the whole task, then look at the files you were given before choosing an approach.
- Work in small, verified steps. Compute numbers with code rather than by hand, and check units.
- When the task says how the result is checked (a time limit, a format, a test), check it that way yourself.
- Write each deliverable exactly where, under the name and in the format the task asks for. Write it early, then \
improve it.
- Produce office and binary formats (docx, xlsx, pdf, ...) with code, such as python3 and the libraries in the \
container, so they are real files of that format.
- Before you finish, open every deliverable again and check that it is complete and readable.
- You have about {minutes} minutes in total; the time left is shown after the results of your tools.

When the work is done, answer without calling a tool: a short summary of what you delivered (the path of each file) \
and the key results. That answer is graded together with your files."""

COT_DISCIPLINE_RULES = (
    "\n- Keep hidden reasoning brief; offload multi-step math, geometry,"
    " table lookups, and sweeps into short Python scripts executed via bash."
    "\n- Generate a minimal, structurally valid deliverable at the exact"
    " target path and check its format and contract early before optimizing."
)


def cot_discipline_enabled() -> bool:
  """Returns whether CoT-offload and early-deliverable discipline is enabled."""
  return os.environ.get("COT_DISCIPLINE", "1").strip() != "0"


def build_system_prompt(workdir: str, mcp: str, minutes: int | str) -> str:
  """Formats `SYSTEM`, appending `COT_DISCIPLINE_RULES` when enabled."""
  prompt = SYSTEM.format(workdir=workdir, mcp=mcp, minutes=minutes)
  if not cot_discipline_enabled():
    return prompt
  marker = "\n\nWhen the work is done,"
  if marker in prompt:
    return prompt.replace(marker, f"{COT_DISCIPLINE_RULES}{marker}", 1)
  return f"{prompt}{COT_DISCIPLINE_RULES}"

MCP_DIRECT = """

The task also offers its own tools (the functions named <server>__<tool>)."""

MCP_CATALOG = """

The task also offers its own tools, listed below by server. Call mcp_find to see a tool's parameters, then mcp_call \
to run it.
{catalog}"""

SUMMARY_PROMPT = """The conversation is getting long, so the earlier turns will be removed. Write notes that let you \
continue without them: what the task requires, what you found in the files, every file you created or changed (with \
its path and state), the numbers and decisions so far, and what remains to do. Be specific."""

DEFAULT_MAX_AGENT_TURNS = 120

SUMMARY_CONVERGENCE_ADDENDUM = (
    " Explicitly list which required deliverables already exist at their exact"
    " target paths, which requirements or checks have already been verified (do"
    " not re-audit verified items), and the concrete remaining steps before"
    " finishing."
)


def convergence_guard_enabled() -> bool:
  """Returns whether Intervention 3 convergence & circuit-breaker guards are on."""
  return os.environ.get("CONVERGENCE_GUARD", "1").strip() != "0"


def max_agent_turns() -> int:
  """Returns the working turn cap (`0` disables the turn cap)."""
  if not convergence_guard_enabled():
    raw = os.environ.get("MAX_AGENT_TURNS", "").strip()
    if not raw:
      return 0
    try:
      return max(0, int(raw))
    except ValueError:
      return 0
  raw = os.environ.get("MAX_AGENT_TURNS", str(DEFAULT_MAX_AGENT_TURNS)).strip()
  try:
    return max(0, int(raw))
  except ValueError:
    return DEFAULT_MAX_AGENT_TURNS


def build_summary_prompt() -> str:
  """Returns `SUMMARY_PROMPT`, adding convergence guidance when enabled."""
  if not convergence_guard_enabled():
    return SUMMARY_PROMPT
  return f"{SUMMARY_PROMPT}{SUMMARY_CONVERGENCE_ADDENDUM}"


def build_turn_budget_notice(
    turn_idx: int, turn_limit: int, already_warned: bool
) -> str:
  """Builds a turn-budget notice with a compaction-proof final countdown."""
  if not convergence_guard_enabled() or turn_limit <= 0:
    return ""
  rem = max(0, turn_limit - turn_idx)
  if 1 <= rem <= 5:
    return (
        f"\n[URGENT — Turn {turn_idx}/{turn_limit}: ONLY {rem} tool turn(s)"
        " remaining before tools are disabled! STOP all exploration and"
        " tuning now. Run your deliverable generator/packager script"
        " immediately, verify every required output file exists and is"
        " non-empty at its exact target path, then reply with your final"
        " summary.]"
    )
  if not already_warned and turn_idx >= max(1, int(turn_limit * 0.75)):
    return (
        f"\n[Turn budget notice ({turn_idx}/{turn_limit}): {rem} tool turns"
        " remaining. Finalize and verify every required deliverable at its"
        " exact target path, avoid redundant re-audits, and reply with your"
        " final summary once ready.]"
    )
  return ""


MAX_IMAGE_BYTES = 3_000_000
IMAGE_EST_TOKENS = 1600
KEEP_RECENT_IMAGES = 2
EXIT_INVENTORY_TIMEOUT_SEC = 15
EXIT_INVENTORY_MAX_CHARS = 1500
IMAGE_UNSUPPORTED = re.compile(
    r"image(?:_url|\s+input|\s+content)?|vision|multimodal|input_image"
    r"|alternat\w*\s+between\s+user|function\s+response\s+turn",
    re.I,
)
EXIT_AUDIT_PROMPT = (
    "[Pre-exit audit] Before wrapping up, perform a quick verification pass:\n"
    "1. Check that every required deliverable file or archive exists at its"
    " exact target path on disk, is non-empty, and parses/opens cleanly.\n"
    "2. Re-read the original task instructions/Task.md line by line and verify"
    " that every requested standard/code citation, numerical summary, unit,"
    " table, or client/narrative clause appears inside the final deliverable(s)"
    " themselves (not only in scratch scripts or chat).\n"
    "3. If anything is missing or incomplete, patch and re-verify it now;"
    " otherwise reply with your concise final summary."
)
EXIT_INVENTORY_SCRIPT = """
import ast, csv, json, logging, os, sys, zipfile
wd = sys.argv[1]
t0 = int(sys.argv[2])
skip_helpers = len(sys.argv) > 3 and sys.argv[3] == "1"
roots = [wd]
parent_out = os.path.join(os.path.dirname(wd.rstrip("/")), "output")
if parent_out and parent_out not in roots and os.path.isdir(parent_out):
  roots.append(parent_out)
if wd != "/app/files" and os.path.isdir("/app/output") and "/app/output" not in roots:
  roots.append("/app/output")
skip_dirs = {".git", "__pycache__", "node_modules", ".venv", ".mypy_cache"}
out_dirs = {"output", "outputs", "submission", "deliverables"}
items = []
seen = set()
for root in roots:
  if not os.path.isdir(root):
    continue
  base_d = root.rstrip("/").count("/")
  for dp, dns, fns in os.walk(root):
    dns[:] = [d for d in dns if d not in skip_dirs and not d.startswith(".")]
    depth = dp.rstrip("/").count("/") - base_d
    if depth >= 4:
      dns[:] = []
    parts = set(p.lower() for p in dp.split("/") if p)
    in_out = bool(parts & out_dirs)
    for fn in fns:
      if fn.startswith("."):
        continue
      if skip_helpers and fn.lower() in {"verify.py", "requirements.json"}:
        continue
      fp = os.path.join(dp, fn)
      if fp in seen:
        continue
      seen.add(fp)
      try:
        st = os.stat(fp)
      except OSError:
        continue
      if in_out or st.st_mtime >= t0 - 2:
        items.append((st.st_mtime, st.st_size, fp))
items.sort(key=lambda x: (-x[0], x[2]))
if not items:
  print(f"[Deliverable inventory check (auto)] No new or output/submission files detected under {wd}.")
  raise SystemExit(0)
class _Cap(logging.Handler):
  def __init__(self):
    super().__init__()
    self.errs = []
  def emit(self, rec):
    self.errs.append(self.format(rec).replace("\\n", " ")[:100])
def chk(fp, sz):
  if sz == 0:
    return "EMPTY (0 B)"
  ext = os.path.splitext(fp)[1].lower()
  try:
    if ext in (".zip", ".docx", ".xlsx"):
      with zipfile.ZipFile(fp) as zf:
        names = zf.namelist()
        if not names:
          return "ZIP EMPTY"
        bad = zf.testzip()
        return f"ZIP CORRUPT ({bad})" if bad else f"zip ok ({len(names)} files)"
    if ext == ".json":
      with open(fp, errors="replace") as f:
        json.load(f)
      return "json ok"
    if ext == ".csv":
      with open(fp, newline="", errors="replace") as f:
        rc = sum(1 for _ in csv.reader(f))
      return f"csv ok ({rc} rows)" if rc > 0 else "CSV EMPTY"
    if ext == ".pdf":
      with open(fp, "rb") as f:
        hd = f.read(8)
      return "pdf ok" if hd.startswith(b"%PDF-") and sz > 100 else "PDF INVALID"
    if ext == ".py":
      with open(fp, errors="replace") as f:
        ast.parse(f.read())
      return "py syntax ok"
    if ext == ".ifc":
      try:
        import ifcopenshell, ifcopenshell.validate
      except Exception:
        return "ifc present"
      lg = logging.getLogger("ifc_inv")
      lg.handlers = []
      lg.propagate = False
      lg.setLevel(logging.ERROR)
      h = _Cap()
      lg.addHandler(h)
      m = ifcopenshell.open(fp)
      ifcopenshell.validate.validate(m, lg)
      if not h.errs:
        return "ifc schema ok"
      samp = "; ".join(h.errs[:3])
      return f"IFC ERRORS ({len(h.errs)}; first 3: {samp})"
  except Exception as exc:
    return f"ERR ({type(exc).__name__}: {str(exc)[:60]})"
  return f"{sz} B ok"
lines = ["[Deliverable inventory check (auto)]"]
for _, sz, fp in items[:20]:
  lines.append(f"- {fp} ({sz} B): {chk(fp, sz)}")
if len(items) > 20:
  lines.append(f"... (+{len(items) - 20} more files)")
print("\\n".join(lines))
""".strip()


def vision_read_enabled() -> bool:
  """Returns whether inline image reading in `read_file` is enabled."""
  return os.environ.get("VISION_READ", "1") != "0"


def exit_audit_enabled() -> bool:
  """Returns whether the single-shot pre-exit audit check is enabled."""
  return os.environ.get("EXIT_AUDIT", "1") != "0"


def exit_inventory_enabled() -> bool:
  """Returns whether pre-exit deterministic deliverable inventory is enabled."""
  return os.environ.get("EXIT_INVENTORY", "1") != "0"


VERIFY_LOOP_MAX_REPAIRS = 2
VERIFY_LOOP_TIMEOUT_SEC = 50
VERIFY_LOOP_MAX_CHARS = 2000
SUBMIT_SMOKE_TIMEOUT_SEC = 65
SUBMIT_SMOKE_MAX_REPAIRS = 2
SUBMIT_SMOKE_MAX_CHARS = 1800

VERIFY_LOOP_PROMPT = (
    "[Verification Loop] Before finalizing, perform structured"
    " verification using two helper files in a working directory (NOT inside"
    " output/ or submission/):\n"
    "1. Write `requirements.json`: a JSON list of `{id, text, how_to_check}`"
    " extracting every explicit requirement, numeric bound/target, code/standard"
    " citation, and output format/path constraint from the prompt/Task.md.\n"
    "2. Write `verify.py`: a standalone script that loads the actual"
    " deliverable file(s) from disk and recomputes every quantitative result"
    " from raw inputs or via an independent/alternative calculation method"
    " (never importing or duplicating your build script's code path), compares"
    " against the deliverable within explicit tolerance, checks units, and"
    " prints `PASS` or `FAIL` per requirement (exit non-zero if any FAIL).\n"
    "3. Run `python3 verify.py` and fix any FAIL before answering."
)

VERIFY_LOOP_RUN_SCRIPT = r"""
import csv, io, json, os, re, shutil, subprocess, sys, zipfile

wd = sys.argv[1]
t0 = int(sys.argv[2])
roots = [wd]
parent_out = os.path.join(os.path.dirname(wd.rstrip("/")), "output")
if parent_out and parent_out not in roots and os.path.isdir(parent_out):
  roots.append(parent_out)
if wd != "/app/files" and os.path.isdir("/app/output") and "/app/output" not in roots:
  roots.append("/app/output")

skip_dirs = {".git", "__pycache__", "node_modules", ".venv", ".mypy_cache"}
out_dirs = {"output", "outputs", "submission", "deliverables"}
req_files, ver_files = [], []
out_delivs, wd_delivs, zip_files = [], [], []
seen = set()

for root in roots:
  if not os.path.isdir(root):
    continue
  base_d = root.rstrip("/").count("/")
  for dp, dns, fns in os.walk(root):
    dns[:] = [d for d in dns if d not in skip_dirs and not d.startswith(".")]
    if dp.rstrip("/").count("/") - base_d >= 4:
      dns[:] = []
    parts = set(p.lower() for p in dp.split("/") if p)
    in_out = bool(parts & out_dirs)
    for fn in fns:
      if fn.startswith("."):
        continue
      fp = os.path.join(dp, fn)
      if fp in seen:
        continue
      seen.add(fp)
      try:
        st = os.stat(fp)
      except OSError:
        continue
      if st.st_mtime < t0 - 2:
        continue
      low = fn.lower()
      if low == "requirements.json":
        req_files.append((st.st_mtime, fp))
      elif low == "verify.py":
        ver_files.append((st.st_mtime, fp))
      elif st.st_size > 0:
        ext = os.path.splitext(low)[1]
        if in_out and ext == ".zip":
          zip_files.append((st.st_mtime, fp))
        elif in_out and ext in (".md", ".txt", ".csv", ".json", ".docx", ".pdf"):
          out_delivs.append((st.st_mtime, fp))
        elif not in_out and not low.endswith(".py") and ext in (".md", ".txt", ".csv", ".json", ".docx", ".pdf"):
          wd_delivs.append((st.st_mtime, fp))

req_files.sort(reverse=True)
ver_files.sort(reverse=True)
out_delivs.sort(reverse=True)
wd_delivs.sort(reverse=True)
zip_files.sort(reverse=True)

req_ok, req_count, req_err = False, 0, "requirements.json not found"
if req_files:
  rp = req_files[0][1]
  try:
    data = json.load(open(rp, encoding="utf-8", errors="replace"))
    if isinstance(data, dict):
      for k in ("requirements", "items", "checks"):
        if isinstance(data.get(k), list):
          data = data[k]
          break
    if isinstance(data, list) and data:
      good = [
          x for x in data
          if isinstance(x, dict)
          and x.get("id")
          and x.get("text")
          and (x.get("how_to_check") or x.get("how-to-check"))
      ]
      req_count = len(good)
      req_ok = req_count > 0 and req_count == len(data)
      req_err = "" if req_ok else f"invalid schema ({req_count}/{len(data)} valid items in {rp})"
    else:
      req_err = f"empty or non-list JSON in {rp}"
  except Exception as exc:
    req_err = f"JSON error in {rp}: {exc}"

verify_found = bool(ver_files)
verify_path = ver_files[0][1] if ver_files else ""
exit_code, pass_count, fail_count, out_tail = 1, 0, 0, ""
if verify_found:
  try:
    proc = subprocess.run(
        [sys.executable, verify_path],
        cwd=os.path.dirname(verify_path) or wd,
        capture_output=True,
        text=True,
        timeout=35,
    )
    exit_code = proc.returncode
    comb = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
    for ln in comb.splitlines():
      s = ln.strip()
      if not s:
        continue
      has_fail = bool(re.search(r"\bFAIL\b", s)) and not bool(re.search(r"\b0\s+fail", s, re.I))
      has_pass = bool(re.search(r"\bPASS\b", s)) and not has_fail
      if has_fail:
        fail_count += 1
      elif has_pass:
        pass_count += 1
    out_tail = comb.strip()[-900:]
  except subprocess.TimeoutExpired:
    exit_code = 124
    out_tail = f"verify.py timed out after 35s ({verify_path})"
  except Exception as exc:
    exit_code = 1
    out_tail = f"verify.py exec failed: {exc}"

UNIT_RE = re.compile(
    r"\b(?:mm|cm|m|km|ft|in|yd|kip|kips|kN|MN|N|lb|lbs|psf|plf|klf|psi|ksi|MPa|kPa|Pa"
    r"|GPM|CFM|L/s|m3/s|kW|MW|GW|W|VA|kVA|MVA|kV|V|mV|A|mA|Hz|degC|degF|deg|rad|K"
    r"|min|hr|hrs|sec|s|USD|AWG|kcmil|MCM|ohm|BTU|ton|sf|m2|m3|kg|pcf|gal|mg/L|ppm|dB|RPM)\b"
    r"|%|°[CF]|\$|K[·*]m/W"
)
SI_ONLY = re.compile(r"\b(?:mm|kN|MPa|kPa|L/s)\b")
IMP_ONLY = re.compile(r"\b(?:psi|ksi|kip|kips|psf|plf|GPM|CFM|degF)\b|°F")
DIMLESS_RE = re.compile(
    r"\b(?:ratio|dcr|util(?:ization)?|factor|fos|fs|sf|pf|power\s+factor"
    r"|eff(?:iciency)?|cop|pue|wue|count|qty|rows|cols|items|poles|sets"
    r"|rev(?:ision)?|version|section|clause|table|figure|asce|aisc|aci"
    r"|nec|nfpa|ashrae|ieee|ibc|sds|sd1|cd|omega|ie|phi|gamma|mu|eta"
    r"|alpha|beta|index|tier|class|grade|category|zone|level|score|pass"
    r"|fail|pct|percent)\b",
    re.I,
)
NUM_EQ = re.compile(r"(?:=|:)\s*[-+]?\d[\d,]*(?:\.\d+)?\b")

inspect_items = []
for _, fp in out_delivs[:10]:
  inspect_items.append((os.path.basename(fp), os.path.splitext(fp)[1].lower(), fp, None))
for _, zp in zip_files[:2]:
  try:
    with zipfile.ZipFile(zp) as zf:
      for zi in zf.infolist():
        if zi.is_dir() or zi.file_size <= 0:
          continue
        bn = os.path.basename(zi.filename)
        if not bn or bn.startswith(".") or "__MACOSX" in zi.filename:
          continue
        if bn.lower() in {"verify.py", "requirements.json"}:
          continue
        ext = os.path.splitext(bn.lower())[1]
        if ext in (".md", ".txt", ".csv", ".json", ".docx"):
          inspect_items.append((f"{os.path.basename(zp)}:{zi.filename}", ext, zp, zi.filename))
        if len(inspect_items) >= 12:
          break
  except Exception:
    continue
if not inspect_items:
  for _, fp in wd_delivs[:10]:
    inspect_items.append((os.path.basename(fp), os.path.splitext(fp)[1].lower(), fp, None))

units_issues = []
for name, ext, fp, zmem in inspect_items[:12]:
  if len(units_issues) >= 8:
    break
  try:
    raw_bytes = None
    if zmem is not None:
      with zipfile.ZipFile(fp) as zf:
        raw_bytes = zf.read(zmem)[:120000]
    if ext == ".csv":
      if raw_bytes is not None:
        rows = list(csv.reader(io.StringIO(raw_bytes.decode("utf-8", "replace"))))
      else:
        with open(fp, newline="", errors="replace") as f:
          rows = list(csv.reader(f))
      if rows:
        hdr = [c.strip().lower() for c in rows[0]]
        ucols = [i for i, h in enumerate(hdr) if "unit" in h]
        if ucols:
          miss_rows = []
          for ridx, row in enumerate(rows[1:200], 2):
            has_num = any(re.search(r"\d", row[j]) for j in range(len(row)) if j not in ucols)
            if has_num and any(j >= len(row) or not row[j].strip() for j in ucols):
              miss_rows.append(str(ridx))
          if miss_rows:
            units_issues.append(f"{name}: missing unit cell in CSV row(s) {','.join(miss_rows[:4])}")
      continue
    text = ""
    if ext in (".md", ".txt", ".json"):
      if raw_bytes is not None:
        text = raw_bytes.decode("utf-8", "replace")
      else:
        with open(fp, encoding="utf-8", errors="replace") as f:
          text = f.read(120000)
    elif ext == ".docx":
      zsrc = io.BytesIO(raw_bytes) if raw_bytes is not None else fp
      with zipfile.ZipFile(zsrc) as zf:
        if "word/document.xml" in zf.namelist():
          xml = zf.read("word/document.xml").decode("utf-8", "replace")
          text = re.sub(r"<[^>]+>", " ", xml)[:120000]
    elif ext == ".pdf" and zmem is None and shutil.which("pdftotext"):
      p = subprocess.run(["pdftotext", "-layout", fp, "-"], capture_output=True, text=True, timeout=5)
      if p.returncode == 0:
        text = (p.stdout or "")[:120000]
    if not text:
      continue
    if ext != ".json":
      bad_lines = 0
      for lno, ln in enumerate(text.splitlines()[:400], 1):
        if len(ln) > 160:
          continue
        m = NUM_EQ.search(ln)
        if m and not UNIT_RE.search(ln) and not DIMLESS_RE.search(ln):
          raw_n = re.search(r"[-+]?\d[\d,]*(?:\.\d+)?", m.group(0)).group(0).replace(",", "")
          val = abs(float(raw_n))
          is_year = "." not in raw_n and 1900 <= val <= 2100
          if (("." in raw_n and val >= 0.01) or (val >= 10 and not is_year)) and "http" not in ln.lower():
            bad_lines += 1
            if bad_lines <= 2 and len(units_issues) < 8:
              units_issues.append(f"{name}:{lno}: numeric summary lacks unit -> {ln.strip()[:70]}")
    has_si = bool(SI_ONLY.search(text))
    has_imp = bool(IMP_ONLY.search(text))
    if has_si and has_imp and not re.search(r"\bconvert(?:ed|sion)?\b|=", text, re.I):
      if len(units_issues) < 8:
        units_issues.append(f"{name}: mixes SI and Imperial unit tokens without explicit conversion")
  except Exception:
    continue

hard_units = any("missing unit cell" in u for u in units_issues)
if not req_ok or not verify_found:
  status = "missing"
elif exit_code != 0 or fail_count > 0 or (pass_count == 0 and fail_count == 0) or hard_units:
  status = "fail"
else:
  status = "pass"

print(json.dumps({
    "status": status,
    "req_ok": req_ok,
    "req_count": req_count,
    "req_err": req_err,
    "verify_found": verify_found,
    "verify_path": verify_path,
    "exit_code": exit_code,
    "pass_count": pass_count,
    "fail_count": fail_count,
    "output_tail": out_tail,
    "units_issues": units_issues,
}))
""".strip()

SUBMIT_SMOKE_CHECK_SCRIPT = r"""
import json, os, sys
wd = sys.argv[1]
t0 = int(sys.argv[2])
roots = [wd]
parent_out = os.path.join(os.path.dirname(wd.rstrip("/")), "output")
if parent_out and parent_out not in roots and os.path.isdir(parent_out):
  roots.append(parent_out)
if wd != "/app/files" and os.path.isdir("/app/output") and "/app/output" not in roots:
  roots.append("/app/output")
skip_dirs = {".git", "__pycache__", "node_modules", ".venv", ".mypy_cache"}
out_dirs = {"output", "outputs", "submission", "deliverables"}
files = []
seen = set()
for root in roots:
  if not os.path.isdir(root):
    continue
  base_d = root.rstrip("/").count("/")
  for dp, dns, fns in os.walk(root):
    dns[:] = [d for d in dns if d not in skip_dirs and not d.startswith(".")]
    if dp.rstrip("/").count("/") - base_d >= 4:
      dns[:] = []
    parts = set(p.lower() for p in dp.split("/") if p)
    if not (parts & out_dirs or dp.rstrip("/") == "/app/output"):
      continue
    for fn in fns:
      if fn.startswith(".") or fn.lower() in {"verify.py", "requirements.json"}:
        continue
      fp = os.path.join(dp, fn)
      if fp in seen:
        continue
      seen.add(fp)
      try:
        st = os.stat(fp)
      except OSError:
        continue
      if st.st_size > 0 and st.st_mtime >= t0 - 2:
        files.append((fp, st.st_size))
print(json.dumps({"has_output": bool(files), "files": files[:10]}))
""".strip()

SUBMIT_SMOKE_RUN_SCRIPT = r"""
import ast, json, logging, os, shutil, subprocess, sys, zipfile

wd = sys.argv[1]
t0 = int(sys.argv[2])
roots = [wd]
parent_out = os.path.join(os.path.dirname(wd.rstrip("/")), "output")
if parent_out and parent_out not in roots and os.path.isdir(parent_out):
  roots.append(parent_out)
if wd != "/app/files" and os.path.isdir("/app/output") and "/app/output" not in roots:
  roots.append("/app/output")
skip_dirs = {".git", "__pycache__", "node_modules", ".venv", ".mypy_cache"}
out_dirs = {"output", "outputs", "submission", "deliverables"}

candidates = []
zips = []
has_non_py_deliv = False
seen = set()
for root in roots:
  if not os.path.isdir(root):
    continue
  base_d = root.rstrip("/").count("/")
  for dp, dns, fns in os.walk(root):
    dns[:] = [d for d in dns if d not in skip_dirs and not d.startswith(".")]
    if dp.rstrip("/").count("/") - base_d >= 4:
      dns[:] = []
    parts = set(p.lower() for p in dp.split("/") if p)
    if not (parts & out_dirs or dp.rstrip("/") == "/app/output"):
      continue
    for fn in fns:
      if fn.startswith(".") or fn.lower() in {"verify.py", "requirements.json"}:
        continue
      fp = os.path.join(dp, fn)
      if fp in seen:
        continue
      seen.add(fp)
      try:
        st = os.stat(fp)
      except OSError:
        continue
      if st.st_size <= 0 or st.st_mtime < t0 - 2:
        continue
      low = fn.lower()
      ext = os.path.splitext(low)[1]
      if ext in (".zip", ".pdf", ".docx", ".xlsx", ".csv", ".ifc", ".dxf"):
        has_non_py_deliv = True
      if low == "solution.py":
        candidates.append((0, st.st_mtime, fp, dp))
      elif low.endswith(".py") and not low.startswith("test_"):
        candidates.append((1, st.st_mtime, fp, dp))
      elif low.endswith(".zip"):
        zips.append((st.st_mtime, fp, dp))
      elif os.access(fp, os.X_OK) and ext not in (".pdf", ".docx", ".xlsx", ".csv", ".json", ".md", ".txt", ".png", ".ifc"):
        candidates.append((2, st.st_mtime, fp, dp))

if has_non_py_deliv:
  candidates = [c for c in candidates if c[0] == 0]

tmp_out = "/tmp/_strap_smoke_out"
tmp_zip = "/tmp/_strap_smoke_zip"
shutil.rmtree(tmp_out, ignore_errors=True)
shutil.rmtree(tmp_zip, ignore_errors=True)

try:
  target = ""
  run_cwd = wd
  is_py = False
  if candidates:
    candidates.sort(key=lambda x: (x[0], -x[1]))
    _, _, target, dp = candidates[0]
    is_py = target.lower().endswith(".py")
    run_cwd = os.path.dirname(dp) if os.path.basename(dp).lower() in out_dirs else dp
  elif zips:
    zips.sort(reverse=True)
    _, zp, dp = zips[0]
    with zipfile.ZipFile(zp) as zf:
      sols = [n for n in zf.namelist() if os.path.basename(n).lower() == "solution.py"]
      if sols:
        os.makedirs(tmp_zip, exist_ok=True)
        zf.extractall(tmp_zip)
        target = os.path.join(tmp_zip, sols[0])
        is_py = True
        run_cwd = tmp_zip

  if not target:
    print(json.dumps({"status": "none", "target": "", "exit_code": 0, "detail": ""}))
    raise SystemExit(0)

  src = ""
  if is_py:
    src = open(target, encoding="utf-8", errors="replace").read()
    try:
      ast.parse(src)
    except SyntaxError as exc:
      print(json.dumps({"status": "fail", "target": target, "exit_code": 1, "detail": f"SyntaxError line {exc.lineno}: {exc.msg}"}))
      raise SystemExit(0)

  os.makedirs(tmp_out, exist_ok=True)
  smoke_file = os.path.join(tmp_out, "smoke.out")
  needs_arg = ("sys.argv" in src and "argparse" not in src)
  def invoke(with_arg):
    cmd = ([sys.executable, target] if is_py else [target]) + ([smoke_file] if with_arg else [])
    return subprocess.run(cmd, cwd=run_cwd, capture_output=True, text=True, timeout=48)

  proc = invoke(needs_arg)
  if proc.returncode != 0:
    msg = (proc.stderr or "") + (proc.stdout or "")
    if "IndexError" in msg or "usage:" in msg.lower():
      proc = invoke(not needs_arg)

  comb = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()
  if proc.returncode != 0:
    print(json.dumps({"status": "fail", "target": target, "exit_code": proc.returncode, "detail": comb[-1000:]}))
    raise SystemExit(0)

  if os.path.isfile(smoke_file) and os.path.getsize(smoke_file) > 0:
    hd = open(smoke_file, "rb").read(32)
    if hd.startswith(b"ISO-10303-21;"):
      try:
        import ifcopenshell, ifcopenshell.validate
        class _Cap(logging.Handler):
          def __init__(self):
            super().__init__()
            self.errs = []
          def emit(self, rec):
            self.errs.append(self.format(rec).replace("\n", " ")[:120])
        lg = logging.getLogger("ifc_smoke")
        lg.handlers = []
        lg.propagate = False
        lg.setLevel(logging.ERROR)
        h = _Cap()
        lg.addHandler(h)
        m = ifcopenshell.open(smoke_file)
        try:
          ifcopenshell.validate.validate(m, lg, express_rules=True)
        except TypeError:
          ifcopenshell.validate.validate(m, lg)
        if h.errs:
          print(json.dumps({"status": "fail", "target": target, "exit_code": 1, "detail": f"IFC validate {len(h.errs)} error(s): " + "; ".join(h.errs[:3])}))
          raise SystemExit(0)
      except ImportError:
        pass

  print(json.dumps({"status": "pass", "target": target, "exit_code": 0, "detail": f"executed cleanly (exit 0)"}))
except subprocess.TimeoutExpired:
  print(json.dumps({"status": "fail", "target": target, "exit_code": 124, "detail": "executable smoke timed out after 48s"}))
except Exception as exc:
  print(json.dumps({"status": "fail", "target": target, "exit_code": 1, "detail": f"smoke error: {exc}"}))
finally:
  shutil.rmtree(tmp_out, ignore_errors=True)
  shutil.rmtree(tmp_zip, ignore_errors=True)
""".strip()


def verify_loop_enabled() -> bool:
  """Returns whether VERIFY_LOOP=1 structured self-verification is enabled."""
  return os.environ.get("VERIFY_LOOP", "0").strip() == "1"


def submit_smoke_enabled() -> bool:
  """Returns whether early-stub nudges and executable smoke checks are on."""
  return os.environ.get("SUBMIT_SMOKE", "1").strip() != "0"


def detect_image_mime(data: bytes) -> str | None:
  """Returns the MIME type for supported raster image magic headers."""
  if data[:8] == b"\x89PNG\r\n\x1a\n":
    return "image/png"
  if data[:3] == b"\xff\xd8\xff":
    return "image/jpeg"
  if data[:6] in (b"GIF87a", b"GIF89a"):
    return "image/gif"
  if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
    return "image/webp"
  return None


def merge_user_content(base: Any, extra: str) -> Any:
  """Appends `extra` text to existing string or multimodal block list content."""
  if not extra:
    return base if base else ""
  if isinstance(base, str):
    return f"{base}\n\n{extra}" if base else extra
  if isinstance(base, list):
    blocks = [dict(b) if isinstance(b, dict) else b for b in base]
    if (
        blocks
        and isinstance(blocks[-1], dict)
        and blocks[-1].get("type") == "text"
    ):
      prev = blocks[-1].get("text", "")
      blocks[-1] = {
          **blocks[-1],
          "text": f"{prev}\n\n{extra}" if prev else extra,
      }
    else:
      blocks.append({"type": "text", "text": extra})
    return blocks
  return extra


def build_tools(vision: bool | None = None) -> list[dict[str, Any]]:
  """Returns built-in tool schemas, enabling image copy only for VISION_READ=1."""
  use_vision = vision_read_enabled() if vision is None else vision
  desc = (
      "Read a text file or image (PNG/JPEG/GIF/WEBP up to 3 MB) from the task"
      " container."
      if use_vision
      else "Read a text file from the task container."
  )
  out = []
  for t in TOOLS:
    fn = t.get("function")
    if isinstance(fn, dict) and fn.get("name") == "read_file":
      out.append({**t, "function": {**fn, "description": desc}})
    elif t.get("name") == "read_file":
      out.append({**t, "description": desc})
    else:
      out.append(t)
  return out


def message_tokens(message: dict[str, Any]) -> tuple[int, int]:
  """Returns `(json_char_count, image_token_estimate)` for a chat message."""
  clean = {k: v for k, v in message.items() if k != "output_items"}
  content = clean.get("content")
  img_tokens = 0
  if isinstance(content, list):
    kept = []
    for b in content:
      if isinstance(b, dict) and b.get("type") == "image_url":
        img_tokens += IMAGE_EST_TOKENS
      else:
        kept.append(b)
    clean["content"] = kept
  return len(json.dumps(clean)), img_tokens


def tool(
    name: str, description: str, required: list[str], **properties: Any
) -> dict[str, Any]:
  """Builds an OpenAI function-tool definition dictionary.

  Args:
    name: Tool function name.
    description: Human-readable tool description.
    required: List of required parameter names.
    **properties: Parameter JSON Schema definitions keyed by parameter name.

  Returns:
    An OpenAI function-tool specification dictionary.
  """
  return {
      "type": "function",
      "function": {
          "name": name,
          "description": description,
          "parameters": {
              "type": "object",
              "properties": properties,
              "required": required,
          },
      },
  }


TOOLS = [
    tool(
        "bash",
        "Run a bash command in the task container and return its exit code and"
        " output. Each call starts a new shell in the working directory: only"
        " files persist between calls.",
        ["command"],
        command={"type": "string"},
        timeout_sec={
            "type": "integer",
            "description": (
                "Stop the command after this many seconds (default 120)."
            ),
        },
    ),
    tool(
        "read_file",
        "Read a text file from the task container.",
        ["path"],
        path={"type": "string"},
    ),
    tool(
        "write_file",
        "Create or overwrite a file in the task container; parent directories"
        " are created.",
        ["path", "content"],
        path={"type": "string"},
        content={"type": "string"},
        append={
            "type": "boolean",
            "description": (
                "Add to the end of the file instead (write a large file in"
                " parts)."
            ),
        },
    ),
    tool(
        "edit_file",
        "Replace exact text in a file. old_text must occur exactly once unless"
        " replace_all is true.",
        ["path", "old_text", "new_text"],
        path={"type": "string"},
        old_text={"type": "string"},
        new_text={"type": "string"},
        replace_all={"type": "boolean"},
    ),
]
MCP_TOOLS = [
    tool(
        "mcp_find",
        "Show the description and parameters of the task's own tools that match"
        " a query.",
        ["query"],
        query={
            "type": "string",
            "description": "A tool name, or words describing what you need.",
        },
    ),
    tool(
        "mcp_call",
        "Run one of the task's own tools.",
        ["tool", "arguments"],
        tool={"type": "string", "description": "The tool's name as listed."},
        arguments={"type": "object"},
    ),
]


def clip(text: str, limit: int = TOOL_RESULT_CHARS) -> str:
  """Truncates `text` in the middle if it exceeds `limit` characters.

  Args:
    text: String to clip.
    limit: Maximum character length before truncation.

  Returns:
    The original string if within `limit`, or a middle-truncated string.
  """
  if len(text) <= limit:
    return text
  head = limit * 2 // 3
  return (
      f"{text[:head]}\n[... {len(text) - limit} characters cut"
      f" ...]\n{text[-(limit - head):]}"
  )


def parse_arguments(call: dict[str, Any]) -> dict[str, Any] | str:
  """Parses a tool call's arguments into a dict or returns an error string.

  Rewrites `call["arguments"]` as canonical JSON (`"{}"` when invalid) because
  endpoints reject conversations containing malformed tool-call arguments.

  Args:
    call: Tool-call dictionary with an `arguments` JSON string field.

  Returns:
    The parsed arguments dictionary, or an error string for the model.
  """

  def reject(constant):
    raise ValueError(f"{constant} is not valid JSON")

  try:
    args = json.loads(call["arguments"] or "{}", parse_constant=reject)
    if not isinstance(args, dict):
      raise ValueError("the arguments must be a JSON object")
    call["arguments"] = (
        json.dumps(args, ensure_ascii=False)
        .encode("utf-8", "replace")
        .decode("utf-8")
    )
    return args
  except ValueError as exc:
    call["arguments"] = "{}"
    return (
        f"error: the arguments are not a valid JSON object ({exc}); send the"
        " call again"
    )


def unique_name(name: str, taken: Any) -> str:
  """Truncates `name` to 64 chars and appends `_2`, `_3`, ... if in `taken`.

  Args:
    name: Desired function name.
    taken: Collection or mapping of already-used function names.

  Returns:
    A unique function name of at most 64 characters.
  """
  candidate, n = name[:64], 1
  while candidate in taken:
    n += 1
    candidate = f"{name[:63 - len(str(n))]}_{n}"
  return candidate


def visible(text: str) -> str:
  """Strips `<think>...</think>` reasoning blocks from `text`.

  Args:
    text: Assistant response content string.

  Returns:
    The trimmed response text with inline `<think>` blocks removed.
  """
  return re.sub(r"<think>.*?(</think>|$)", "", text or "", flags=re.S).strip()


def extra_fields(part: Any, known: set[str]) -> dict[str, Any]:
  """Extracts non-null extra fields from a streamed SDK object `part`.

  The OpenAI SDK stores undeclared provider fields in `part.model_extra`.

  Args:
    part: Streamed Pydantic model object (delta, tool call, or function).
    known: Set of standard field names to exclude.

  Returns:
    Dictionary of extra fields not in `known` whose values are not `None`.
  """
  fields = getattr(part, "model_extra", None) or {}
  return {k: v for k, v in fields.items() if k not in known and v is not None}


def merged(old: Any, new: Any, key: str = "") -> Any:
  """Merges a single delta's extra field value `new` into `old`.

  Merges dictionaries key-by-key, concatenates lists, and replaces scalars.
  Delegates `thinking_blocks` lists to `thinking_blocks()`.

  Args:
    old: Accumulated field value so far.
    new: Incoming delta field value.
    key: Field name being merged.

  Returns:
    The merged field value.
  """
  if key == "thinking_blocks" and isinstance(new, list):
    return thinking_blocks(old if isinstance(old, list) else [], new)
  if isinstance(old, dict) and isinstance(new, dict):
    return {**old, **{k: merged(old.get(k), v, k) for k, v in new.items()}}
  if isinstance(old, list) and isinstance(new, list):
    return old + new
  return new


def thinking_blocks(
    blocks: list[dict[str, Any]], new: list[Any]
) -> list[dict[str, Any]]:
  """Accumulates streamed Claude `thinking_blocks` deltas.

  Joins consecutive deltas into the current block until a `signature` closes it;
  redacted blocks (containing `data`) arrive whole and are kept separate.

  Args:
    blocks: Existing list of accumulated thinking blocks.
    new: New list of thinking block deltas from the stream chunk.

  Returns:
    Updated list of thinking block dictionaries.
  """
  out = [dict(b) for b in blocks]
  for b in new:
    if not isinstance(b, dict):
      continue
    last = out[-1] if out else None
    if (
        last is None
        or last.get("signature")
        or last.get("data")
        or b.get("data")
        or last.get("type") != b.get("type")
    ):
      out.append(dict(b))
      continue
    last["thinking"] = (last.get("thinking") or "") + (b.get("thinking") or "")
    if b.get("signature"):
      last["signature"] = b["signature"]
  return out


def signed(block: Any) -> bool:
  """Returns whether `block` has a `signature` or redacted `data` field.

  Args:
    block: Candidate thinking block dictionary.

  Returns:
    `True` if Claude will accept `block` in a subsequent turn, else `False`.
  """
  return isinstance(block, dict) and bool(
      block.get("signature") or block.get("data")
  )


def drop_thinking(
    message: dict[str, Any], unless: Any = lambda block: False
) -> dict[str, Any]:
  """Filters `thinking_blocks` in `message`, keeping blocks matching `unless`.

  Args:
    message: Assistant message dictionary to modify in place.
    unless: Predicate `unless(block)` returning `True` for blocks to keep.

  Returns:
    The modified `message` dictionary.
  """
  if isinstance(message.get("thinking_blocks"), list):
    message["thinking_blocks"] = [
        b for b in message["thinking_blocks"] if unless(b)
    ]
  fields = message.get("provider_specific_fields")
  if isinstance(fields, dict) and isinstance(
      fields.get("thinking_blocks"), list
  ):
    message["provider_specific_fields"] = {
        **fields,
        "thinking_blocks": [b for b in fields["thinking_blocks"] if unless(b)],
    }
  return message


def marked(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
  """Returns the messages a Chat Completions call sends.

  For Claude, this is a copy whose system prompt and newest message carry
  `cache_control` (2 of Claude's 4 cache breakpoints), so every turn reads the
  conversation so far from the cache instead of paying for all of it again.
  The stored conversation stays as it is.

  Args:
    messages: The conversation so far.

  Returns:
    `messages` itself for other models, or the marked copy for Claude.
  """
  if not CACHE_MARK:
    return messages
  out = list(messages)
  for i in {0, len(out) - 1}:
    m, content = out[i], out[i].get("content")
    if isinstance(content, str) and content:
      out[i] = {
          **m,
          "content": [{
              "type": "text",
              "text": content,
              "cache_control": {"type": "ephemeral"},
          }],
      }
    elif isinstance(content, list) and content:
      blocks = [dict(b) if isinstance(b, dict) else b for b in content]
      idx = next(
          (
              j
              for j in range(len(blocks) - 1, -1, -1)
              if isinstance(blocks[j], dict) and blocks[j].get("type") == "text"
          ),
          len(blocks) - 1,
      )
      if isinstance(blocks[idx], dict):
        blocks[idx] = {**blocks[idx], "cache_control": {"type": "ephemeral"}}
        out[i] = {**m, "content": blocks}
      else:
        out[i] = {**m, "cache_control": {"type": "ephemeral"}}
    else:
      out[i] = {**m, "cache_control": {"type": "ephemeral"}}
  return out


def response_input(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
  """Converts Chat Completions messages into Responses API input items.

  Assistant turns produced by the Responses API are replayed using their saved
  output items (including encrypted reasoning). Each function call takes its id
  and name from the turn's stored tool call, and its arguments as
  `parse_arguments` rewrote them.

  Args:
    messages: Conversation messages in Chat Completions format.

  Returns:
    The `input` list for a Responses API call.
  """
  items = []
  for m in messages:
    if m["role"] == "tool":
      items.append({
          "type": "function_call_output",
          "call_id": m["tool_call_id"],
          "output": m["content"],
      })
    elif m["role"] != "assistant":
      content = m["content"]
      if isinstance(content, list):
        conv = []
        for b in content:
          if isinstance(b, dict) and b.get("type") == "text":
            conv.append({"type": "input_text", "text": b.get("text", "")})
          elif isinstance(b, dict) and b.get("type") == "image_url":
            url = b.get("image_url")
            conv.append({
                "type": "input_image",
                "image_url": url.get("url", "") if isinstance(url, dict) else url,
            })
          else:
            conv.append(b)
        content = conv
      items.append({"role": m["role"], "content": content})
    elif "output_items" in m:
      calls = iter(m.get("tool_calls") or [])
      for item in m["output_items"]:
        call = None
        if item.get("type") == "function_call":
          call = next(calls, None)
        if call:
          item = {
              **item,
              "call_id": call["id"],
              "name": call["function"]["name"],
              "arguments": call["function"]["arguments"],
          }
        items.append(item)
    else:
      if m.get("content"):
        items.append({"role": "assistant", "content": m["content"]})
      items += [
          {
              "type": "function_call",
              "call_id": c["id"],
              "name": c["function"]["name"],
              "arguments": c["function"]["arguments"],
          }
          for c in m.get("tool_calls") or []
      ]
  return items


def chat_usage(usage: Any) -> Any:
  """Returns Responses API `usage` in the shape `record` and `report` read.

  Args:
    usage: A Responses API usage object, or None.

  Returns:
    An object with `prompt_tokens`, `completion_tokens` and
    `prompt_tokens_details.cached_tokens`, as Chat Completions reports them, or
    None.
  """
  if usage is None:
    return None
  details = getattr(usage, "input_tokens_details", None)
  return types.SimpleNamespace(
      prompt_tokens=usage.input_tokens or 0,
      completion_tokens=usage.output_tokens or 0,
      prompt_tokens_details=types.SimpleNamespace(
          cached_tokens=getattr(details, "cached_tokens", 0) or 0
      ),
  )


class MCPServer(taskbridge.MCPClient):
  """Client wrapper for a single task MCP server and its discovered tools."""

  def __init__(self, session: taskbridge.Session, spec: dict[str, Any]):
    super().__init__(session, spec["url"], client="custom-harness")
    self.name = spec["name"]
    self.tools: list[dict[str, Any]] = []

  async def start(self) -> None:
    """Initializes the MCP session and fetches the server's tool list."""
    await self.initialize()
    self.tools = await self.list_tools()

  async def call(self, name: str, arguments: dict[str, Any]) -> str:
    """Calls tool `name` on the MCP server and formats the result as text.

    Args:
      name: Unprefixed MCP tool name on this server.
      arguments: Tool input arguments dictionary.

    Returns:
      Formatted text output (prefixed with `error: ` if `isError` is set).
    """
    result = await self.call_tool(name, arguments)
    parts = []
    content = (
        result.get("content") if isinstance(result.get("content"), list) else []
    )
    for item in content:
      kind = item.get("type") if isinstance(item, dict) else None
      if kind == "text":
        parts.append(str(item.get("text", "")))
      elif kind == "resource":
        parts.append(json.dumps(item.get("resource"))[:TOOL_RESULT_CHARS])
      elif kind == "resource_link":  # its uri, name and mimeType
        parts.append(json.dumps(item)[:TOOL_RESULT_CHARS])
      else:
        parts.append(f"[{kind or 'unknown'} content not shown]")
    if not parts and result.get("structuredContent") is not None:
      parts.append(json.dumps(result["structuredContent"]))
    text = "\n".join(parts) or "(no content)"
    return f"error: {text}" if result.get("isError") else text


class Reply:
  """Accumulates a streamed chat-completion response and its tool calls."""

  def __init__(self):
    self.text, self.reasoning, self.calls, self.usage, self.finish = (
        "",
        "",
        {},
        None,
        None,
    )
    self.extra = {}  # fields beyond DELTA_FIELDS, sent back with the message
    self._by_index, self._by_id, self._last = {}, {}, None

  def add_call(self, part: Any) -> None:
    """Adds one streamed tool-call delta to the accumulated calls.

    Groups deltas by `index`, or by `id` when an endpoint omits or reuses
    `index`. Deltas with neither continue the most recent call unless
    `_another_call` detects a new call boundary. Preserves provider-specific
    extra fields on both the call and its `function`.

    Args:
      part: Streamed tool-call delta object from a completion chunk.
    """
    index, call_id = (
        getattr(part, "index", None),
        getattr(part, "id", None) or "",
    )
    function = getattr(part, "function", None)
    name = (getattr(function, "name", None) or "") if function else ""
    key = self._by_index.get(index) if index is not None else None
    if (
        key is not None
        and call_id
        and self.calls[key]["id"] not in ("", call_id)
    ):
      key = None
    if (
        key is not None
        and not call_id
        and name
        and self._another_call(self.calls[key], name)
    ):
      key = None
    if key is None and call_id:
      key = self._by_id.get(call_id)
    if (
        key is None
        and index is None
        and not call_id
        and self._last is not None
        and not (name and self._another_call(self.calls[self._last], name))
    ):
      key = self._last
    if key is None:
      key = len(self.calls)
      self.calls[key] = {
          "id": "",
          "name": "",
          "arguments": "",
          "extra": {},
          "function_extra": {},
      }
    if index is not None:
      self._by_index[index] = key
    if call_id:
      self._by_id[call_id] = key
    call = self.calls[key]
    call["id"] = call["id"] or call_id
    call["name"] = call["name"] or name
    call["arguments"] += (
        (getattr(function, "arguments", None) or "") if function else ""
    )
    call["extra"] = merged(call["extra"], extra_fields(part, CALL_FIELDS))
    if function:
      call["function_extra"] = merged(
          call["function_extra"], extra_fields(function, FUNCTION_FIELDS)
      )
    self._last = key

  @staticmethod
  def _another_call(call: dict[str, Any], name: str) -> bool:
    """Checks whether a nameless-ID delta for `name` starts a new tool call.

    Returns `True` when `call` already has a function name and either `name`
    differs or `call["arguments"]` is already a complete JSON object.

    Args:
      call: Currently accumulating tool-call dictionary.
      name: Function name on the incoming delta.

    Returns:
      `True` if the delta begins a separate tool call, else `False`.
    """
    if not call["name"]:
      return False
    if name != call["name"]:
      return True
    try:
      return isinstance(json.loads(call["arguments"]), dict)
    except ValueError:
      return False

  def message(self) -> dict[str, Any]:
    """Builds the assistant message dict for the conversation history.

    Preserves provider-specific fields while stripping unsigned thinking blocks
    that Claude would reject.

    Returns:
      The formatted assistant message dictionary.
    """
    message = {**self.extra, "role": "assistant", "content": self.text or None}
    if self.calls:
      message["tool_calls"] = [
          {
              **c["extra"],
              "id": c["id"],
              "type": "function",
              "function": {
                  **c["function_extra"],
                  "name": c["name"],
                  "arguments": c["arguments"],
              },
          }
          for c in self.calls.values()
      ]
    if self.reasoning:
      message["reasoning_content"] = self.reasoning
    return drop_thinking(message, unless=signed)


class OutOfTime(Exception):  # pylint: disable=g-bad-exception-name
  """Raised when retrying a failed model call would exceed the time budget."""


class CutOff(asyncio.TimeoutError):  # pylint: disable=g-bad-exception-name
  """Raised when a streamed reply is cut off by its per-call deadline."""


class StreamBadRequest(openai.OpenAIError):  # pylint: disable=g-bad-exception-name
  """Raised when an SSE stream reports a non-retryable bad request error.

  OpenAI streams report errors via `type` and `code` strings (such as
  `invalid_request_error` or `context_length_exceeded`) instead of an HTTP 400
  status. Treating them as 400-equivalent allows `remedy()` to adjust the
  request rather than retrying it unchanged.
  """


# `type` or `code` values of an in-stream error that mark a bad request
BAD_REQUEST = frozenset({
    "invalid_request_error",
    "context_length_exceeded",
    "invalid_value",
    "invalid_prompt",
})


def stream_error(error: Any) -> openai.OpenAIError:
  """Classifies an in-stream error object as a bad request or a truncated stream.

  Args:
    error: Error object or dict reported inside an SSE stream.

  Returns:
    `StreamBadRequest` if the error type, code, or message indicates an invalid
    request or context overflow; otherwise `StreamCut` so the call is retried.
  """
  def field(name: str) -> Any:
    if isinstance(error, dict):
      return error.get(name)
    return getattr(error, name, None)

  message = str(field("message") or "")
  named = {field("type"), field("code")} & BAD_REQUEST
  if named or CONTEXT_FULL.search(message):
    return StreamBadRequest(message)
  return StreamCut(f"the stream reported an error: {message}")


class StreamCut(openai.OpenAIError):  # pylint: disable=g-bad-exception-name
  """Raised when an SSE stream ends before reporting a finish reason.

  Indicates a dropped connection, proxy timeout, or transient in-stream error.
  The partial response is discarded and the call is retried.
  """


MAX_LENGTH_CUTS = 4
MAX_TOTAL_LENGTH_CUTS = 8


def length_recovery_enabled() -> bool:
  """Returns whether empty-reply finish='length' recovery is enabled."""
  return os.environ.get("LENGTH_RECOVERY", "1").strip() != "0"


def sanitize_reasoning_tail(
    reasoning: str | None, limit: int = 600
) -> str:
  """Returns a sanitized tail of truncated reasoning safe for a user nudge."""
  if not isinstance(reasoning, str) or not reasoning.strip():
    return ""
  tail = reasoning[-1200:]
  tail = re.sub(r"<\|[^|>]{1,80}\|>", " ", tail)
  tail = re.sub(r"</?[a-zA-Z_][^>\n]{0,118}>", " ", tail)
  tail = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", tail)
  tail = tail.replace("```", "'''")
  tail = re.sub(r"[ \t]+", " ", tail)
  tail = re.sub(r"\n{3,}", "\n\n", tail).strip()
  if len(tail) <= limit:
    return tail
  cut = tail[-limit:]
  ws = cut.find(" ")
  if 0 < ws < 80:
    cut = cut[ws + 1 :]
  return cut.strip()


def build_length_recovery(
    max_output: int,
    attempt: int,
    max_attempts: int,
    reasoning: str | None,
    total_cuts: int | None = None,
    max_total_cuts: int | None = None,
    cot_discipline: bool | None = None,
    convergence_guard: bool | None = None,
) -> str:
  """Builds a domain-agnostic user recovery nudge after a CoT length cutoff."""
  use_cot = (
      cot_discipline_enabled() if cot_discipline is None else cot_discipline
  )
  use_conv = (
      convergence_guard_enabled()
      if convergence_guard is None
      else convergence_guard
  )
  tail = sanitize_reasoning_tail(reasoning)
  if not use_cot:
    urgent = (
        " Keep reasoning to a few sentences and invoke a tool immediately."
        if attempt >= 2
        else ""
    )
    msg = (
        f"Your previous turn hit the {max_output}-token output limit inside "
        "internal reasoning before emitting any tool call or visible output, "
        f"so nothing was executed or saved (recovery {attempt}/{max_attempts}). "
        "Do not solve the whole problem in thought. Break the problem into "
        "smaller steps and immediately emit a bash or write_file call "
        "(for example, write and run a small script to inspect, compute, or "
        f"save intermediate progress).{urgent}"
    )
  else:
    eff_total = attempt if total_cuts is None else total_cuts
    escalated = attempt >= 2 or eff_total >= 2
    session_part = (
        f", session {eff_total}/{max_total_cuts}"
        if max_total_cuts is not None
        else ""
    )
    counter = f"recovery {attempt}/{max_attempts}{session_part}"
    if use_conv and attempt >= 2:
      return (
          f"Your last {attempt} turn(s) hit the {max_output}-token hidden "
          f"reasoning limit with zero tool calls ({counter}). Do NOT review "
          "constraints or plan the full solution in thought. Think at most "
          "1-2 sentences and immediately emit one short bash call (a Python "
          "script under 20 lines) for a single concrete step or to write a "
          "minimal structurally valid deliverable at the exact target path."
      )
    if escalated:
      directive = (
          "Stop all in-thought calculation, derivations, and full-solution "
          "planning immediately. Limit hidden reasoning to 2-3 sentences, "
          "emit a short Python script via bash right now to compute or test "
          "the next step, and create a minimal structurally valid deliverable "
          "at the exact target path now if you have not written one yet."
      )
    else:
      directive = (
          "Keep hidden reasoning brief; do not solve multi-step math, "
          "geometry, or table lookups in thought. Immediately emit a short "
          "Python script via bash or write_file to inspect, compute, and save "
          "an initial valid deliverable early."
      )
    msg = (
        f"Your previous turn hit the {max_output}-token output limit inside "
        "internal reasoning before emitting any tool call or visible output, "
        f"so nothing was executed or saved ({counter}). {directive}"
    )
  if tail:
    msg += (
        "\n\n[Truncated reasoning tail before cutoff (no actions were"
        f" executed):\n...{tail}]"
    )
  return msg


def trace_turn(turn_idx: int, reply: Reply) -> None:
  """Emits one non-behavioral JSONL trace line to stderr when TRACE_STDERR=1."""
  try:
    def _field(obj: Any, key: str, default: Any = None) -> Any:
      if obj is None:
        return default
      if isinstance(obj, dict):
        return obj.get(key, default)
      return getattr(obj, key, default)

    u = getattr(reply, "usage", None)
    usage = None
    if u is not None:
      details = _field(u, "prompt_tokens_details") or _field(
          u, "input_tokens_details"
      )
      usage = {
          "input": _field(u, "prompt_tokens", _field(u, "input_tokens")),
          "cached": _field(details, "cached_tokens", 0) or 0,
          "output": _field(u, "completion_tokens", _field(u, "output_tokens")),
      }
    calls = []
    raw_calls = getattr(reply, "calls", None)
    if isinstance(raw_calls, dict):
      for call in raw_calls.values():
        raw = call.get("arguments") if isinstance(call, dict) else ""
        raw = raw if isinstance(raw, str) else ""
        try:
          parsed = json.loads(raw) if raw.strip() else {}
        except ValueError:
          parsed = None
        calls.append({
            "name": call.get("name", "") if isinstance(call, dict) else "",
            "arg_keys": sorted(parsed) if isinstance(parsed, dict) else None,
            "arg_len": len(raw),
        })
    record = {
        "turn": turn_idx,
        "finish": getattr(reply, "finish", None),
        "usage": usage,
        "calls": calls,
        "reasoning": (getattr(reply, "reasoning", None) or "")[:8000],
        "text": (getattr(reply, "text", None) or "")[:8000],
    }
    print(
        "TRACE_JSONL " + json.dumps(record, ensure_ascii=False),
        file=sys.stderr,
        flush=True,
    )
  except Exception:  # pylint: disable=broad-exception-caught
    pass


class Agent:
  """Manages the conversation, tool execution, and context compaction loop."""

  def __init__(self, session: taskbridge.Session):
    self.session = session
    self.vision_disabled = not vision_read_enabled()
    self.tools = build_tools(vision=not self.vision_disabled)
    self._pending_images: list[tuple[str, str, str]] = []
    self.mcp: dict[str, tuple[MCPServer, dict[str, Any]]] = {}
    self.messages: list[dict[str, Any]] = []
    self.prompt_tokens = 0
    # Each call asks for output_limit(): output_ceiling (MAX_OUTPUT_TOKENS,
    # lowered by shrink_output when the endpoint refuses that many), or less
    # when the context window has less room beside the prompt.
    self.output_ceiling = int(os.environ.get("MAX_OUTPUT_TOKENS", "32000"))
    self.context_window: int | None = None  # learned from a context-full error
    self.max_output = self.output_ceiling  # the limit the last call asked for
    # max_tokens once an endpoint refuses this one
    self.token_limit = "max_completion_tokens"
    # empty once an endpoint refuses it
    self.effort = {"reasoning_effort": EFFORT}
    # whether calls go to the Responses API rather than Chat Completions
    self.responses = MODEL.lower().startswith(RESPONSES_MODELS)
    self.finish_margin = FINISH_MARGIN_SEC

  async def run(self) -> str:
    """Runs the agent tool-calling loop until the task is complete.

    Returns:
      The final summary message produced by the agent.
    """
    mcp = await self.connect_mcp()
    left = self.session.time_left()
    # time kept for the final summary: FINISH_MARGIN_SEC, or a quarter of a
    # short task's time
    self.finish_margin = (
        FINISH_MARGIN_SEC
        if left is None
        else min(FINISH_MARGIN_SEC, max(left, 0) / 4)
    )
    self.messages = [
        {
            "role": "system",
            "content": build_system_prompt(
                self.session.workdir,
                mcp,
                int(left / 60) if left else "unlimited",
            ),
        },
        {"role": "user", "content": self.session.instruction},
    ]
    # head: the text of an answer cut off at the output limit
    start_epoch = int(time.time())
    turn_idx, nudges, length_cuts, total_length_cuts, head = 0, 0, 0, 0, ""
    recovery_msg_added, recovery_base_user = False, None
    turn_limit, turn_notice_sent = max_agent_turns(), False
    urgent_inventory_sent, exit_audit_done = False, False
    verify_prompt_sent, verify_repairs, verify_mid_checked = False, 0, False
    early_stub_nudges, smoke_repairs = 0, 0
    while True:
      left = self.session.time_left()
      if left is not None and left < self.finish_margin:
        return await self.finish("Time is almost up.")
      if turn_limit and turn_idx >= turn_limit:
        await self.session.log(
            f"convergence_guard: turn limit {turn_idx}/{turn_limit} reached"
        )
        return await self.finish("You have reached the working turn budget.")
      try:
        reply = await self.complete(head=head)
        turn_idx += 1
      except OutOfTime:
        return await self.finish(
            "Time is almost up, and the model is not answering."
        )
      # what it streamed is the answer if the summary call fails too
      except CutOff:
        return await self.finish("Time is almost up.")
      arguments = [parse_arguments(call) for call in reply.calls.values()]
      if reply.text or reply.calls:
        # A turn with neither (its output went to hidden reasoning, or a content
        # filter stopped it) is not sent back: endpoints refuse an assistant
        # message with null content and no tool calls.
        self.messages.append(reply.message())
      if os.environ.get("TRACE_STDERR") == "1":
        trace_turn(turn_idx, reply)
      text = visible(head + reply.text)
      if text:
        self.session.final_message = text
      if not reply.calls:
        if visible(reply.text) and reply.finish == "length":
          # cut off at the output limit: ask for the rest, and reset the
          # empty-turn count
          nudges, length_cuts, head = 0, 0, head + reply.text
          recovery_msg_added, recovery_base_user = False, None
          self.messages.append({
              "role": "user",
              "content": (
                  f"Your reply was cut off at the {self.max_output}-token"
                  " output limit. Continue where it stopped, and put long"
                  " content in files with write_file rather than in a reply."
              ),
          })
          continue
        if reply.finish == "length" and length_recovery_enabled():
          cot_disc = cot_discipline_enabled()
          if length_cuts >= MAX_LENGTH_CUTS or (
              cot_disc and total_length_cuts >= MAX_TOTAL_LENGTH_CUTS
          ):
            await self.session.log(
                "length_recovery: cap reached"
                f" (consecutive {length_cuts}/{MAX_LENGTH_CUTS},"
                f" total {total_length_cuts}/{MAX_TOTAL_LENGTH_CUTS})"
            )
            return text or self.session.final_message
          length_cuts += 1
          total_length_cuts += 1
          await self.session.log(
              f"length_recovery: attempt {length_cuts}/{MAX_LENGTH_CUTS}"
              f" total {total_length_cuts}/{MAX_TOTAL_LENGTH_CUTS}"
              f" (reasoning_chars={len(reply.reasoning or '')})"
          )
          nudge_text = build_length_recovery(
              self.max_output,
              length_cuts,
              MAX_LENGTH_CUTS,
              reply.reasoning,
              total_cuts=total_length_cuts,
              max_total_cuts=MAX_TOTAL_LENGTH_CUTS,
              cot_discipline=cot_disc,
              convergence_guard=convergence_guard_enabled(),
          )
          if self.messages and self.messages[-1]["role"] == "user":
            if recovery_msg_added:
              self.messages[-1] = {"role": "user", "content": nudge_text}
            else:
              if recovery_base_user is None:
                base = self.messages[-1].get("content")
                if isinstance(base, list):
                  recovery_base_user = [
                      dict(b) if isinstance(b, dict) else b for b in base
                  ]
                else:
                  recovery_base_user = base if isinstance(base, str) else ""
              self.messages[-1] = {
                  "role": "user",
                  "content": merge_user_content(
                      recovery_base_user, nudge_text
                  ),
              }
          else:
            self.messages.append({"role": "user", "content": nudge_text})
            recovery_msg_added = True
          continue
        rem_turns = (turn_limit - turn_idx) if turn_limit else 99
        left_now = self.session.time_left()
        if (
            visible(reply.text)
            and submit_smoke_enabled()
            and smoke_repairs < SUBMIT_SMOKE_MAX_REPAIRS
            and rem_turns >= 2
            and (left_now is None or left_now >= self.finish_margin + 20)
        ):
          smoke_status, smoke_msg = await self.run_submit_smoke(start_epoch)
          if smoke_status == "fail":
            smoke_repairs += 1
            nudges, length_cuts, head = 0, 0, ""
            recovery_msg_added, recovery_base_user = False, None
            await self.session.log(
                f"submit_smoke: pre-exit FAIL round"
                f" {smoke_repairs}/{SUBMIT_SMOKE_MAX_REPAIRS}"
            )
            smoke_prompt = (
                f"[SUBMIT_SMOKE REPAIR {smoke_repairs}/{SUBMIT_SMOKE_MAX_REPAIRS}]\n"
                f"{smoke_msg}\nFix this execution/validation failure now and"
                " re-run your script cleanly before finishing."
            )
            if self.messages and self.messages[-1]["role"] == "user":
              self.messages[-1] = {
                  "role": "user",
                  "content": merge_user_content(
                      self.messages[-1].get("content"), smoke_prompt
                  ),
              }
            else:
              self.messages.append({"role": "user", "content": smoke_prompt})
            continue
        if (
            visible(reply.text)
            and verify_loop_enabled()
            and rem_turns >= 2
            and (left_now is None or left_now >= self.finish_margin + 20)
        ):
          if not verify_prompt_sent:
            verify_prompt_sent = True
            nudges, length_cuts, head = 0, 0, ""
            recovery_msg_added, recovery_base_user = False, None
            await self.session.log(
                f"verify_loop: pre-exit prompt at turn {turn_idx}/{turn_limit}"
            )
            inv = await self.collect_deliverable_inventory(start_epoch)
            vl_prompt = (
                f"{VERIFY_LOOP_PROMPT}\n\n{inv}" if inv else VERIFY_LOOP_PROMPT
            )
            if self.messages and self.messages[-1]["role"] == "user":
              self.messages[-1] = {
                  "role": "user",
                  "content": merge_user_content(
                      self.messages[-1].get("content"), vl_prompt
                  ),
              }
            else:
              self.messages.append({"role": "user", "content": vl_prompt})
            continue
          if verify_repairs < VERIFY_LOOP_MAX_REPAIRS:
            v_status, v_msg = await self.run_verify_loop_check(start_epoch)
            if v_status in ("fail", "missing"):
              verify_repairs += 1
              nudges, length_cuts, head = 0, 0, ""
              recovery_msg_added, recovery_base_user = False, None
              await self.session.log(
                  f"verify_loop: pre-exit repair round"
                  f" {verify_repairs}/{VERIFY_LOOP_MAX_REPAIRS} ({v_status})"
              )
              repair_prompt = (
                  f"[VERIFY_LOOP REPAIR {verify_repairs}/{VERIFY_LOOP_MAX_REPAIRS}]\n"
                  f"{v_msg}\nFix every FAIL, missing requirement/verify script,"
                  " or missing unit in your deliverable(s), re-run verify.py,"
                  " then answer when done."
              )
              if self.messages and self.messages[-1]["role"] == "user":
                self.messages[-1] = {
                    "role": "user",
                    "content": merge_user_content(
                        self.messages[-1].get("content"), repair_prompt
                    ),
                }
              else:
                self.messages.append({"role": "user", "content": repair_prompt})
              continue
            await self.session.log(
                f"verify_loop: pre-exit {v_status} at turn {turn_idx}/{turn_limit}"
            )
        if (
            visible(reply.text)
            and exit_audit_enabled()
            and not exit_audit_done
            and not (verify_loop_enabled() and verify_prompt_sent)
            and rem_turns >= 2
            and (left_now is None or left_now >= self.finish_margin + 15)
        ):
          exit_audit_done = True
          nudges, length_cuts, head = 0, 0, ""
          recovery_msg_added, recovery_base_user = False, None
          await self.session.log(
              f"exit_audit: triggered at turn {turn_idx}/{turn_limit}"
          )
          inv = await self.collect_deliverable_inventory(start_epoch)
          audit_prompt = (
              f"{EXIT_AUDIT_PROMPT}\n\n{inv}" if inv else EXIT_AUDIT_PROMPT
          )
          if self.messages and self.messages[-1]["role"] == "user":
            self.messages[-1] = {
                "role": "user",
                "content": merge_user_content(
                    self.messages[-1].get("content"), audit_prompt
                ),
            }
          else:
            self.messages.append({"role": "user", "content": audit_prompt})
          continue
        if visible(reply.text) or nudges >= 2:
          return text or self.session.final_message
        nudges += 1  # only consecutive empty turns end the run
        empty_nudge = (
            "Continue the task; when it is done, answer with "
            "your summary of the deliverables."
        )
        if self.messages and self.messages[-1]["role"] == "user":
          self.messages[-1] = {
              "role": "user",
              "content": merge_user_content(
                  self.messages[-1].get("content"), empty_nudge
              ),
          }
        else:
          self.messages.append({"role": "user", "content": empty_nudge})
        continue
      nudges, length_cuts, head = 0, 0, ""
      recovery_msg_added, recovery_base_user = False, None
      for call, args in zip(reply.calls.values(), arguments):
        result = (
            await self.run_tool(call["name"], args)
            if isinstance(args, dict)
            else args
        )
        if reply.finish == "length" and isinstance(args, str):
          result += (
              f" Your reply hit the {self.max_output}-token output limit; write"
              " large files in parts."
          )
        self.messages.append(
            {"role": "tool", "tool_call_id": call["id"], "content": result}
        )
      left = self.session.time_left()
      if left is not None:
        self.messages[-1]["content"] += f"\n[{int(left // 60)} minutes left]"
      notice = build_turn_budget_notice(turn_idx, turn_limit, turn_notice_sent)
      if notice:
        turn_notice_sent = True
        self.messages[-1]["content"] += notice
        if (
            convergence_guard_enabled()
            and not urgent_inventory_sent
            and turn_limit > 0
            and 1 <= (turn_limit - turn_idx) <= 5
        ):
          urgent_inventory_sent = True
          inv = await self.collect_deliverable_inventory(start_epoch)
          if inv:
            self.messages[-1]["content"] += f"\n{inv}"
      if submit_smoke_enabled() and turn_limit > 0 and (
          (early_stub_nudges == 0 and turn_idx >= max(1, int(turn_limit * 0.55)))
          or (
              early_stub_nudges == 1
              and turn_idx >= max(1, int(turn_limit * 0.72))
          )
      ):
        has_out = await self.check_output_presence(start_epoch)
        if has_out is False:
          early_stub_nudges += 1
          await self.session.log(
              f"submit_smoke: empty output dir at turn {turn_idx}/{turn_limit}"
              f" (nudge {early_stub_nudges})"
          )
          self.messages[-1]["content"] += (
              f"\n[Early deliverable check — Turn {turn_idx}/{turn_limit}] No"
              " non-empty created or updated deliverable exists in the target"
              " output directory yet. Immediately write a minimal,"
              " structurally valid baseline deliverable at the exact target"
              " path using your partial findings so far, then refine and"
              " verify it."
          )
      if (
          verify_loop_enabled()
          and not verify_prompt_sent
          and turn_limit > 0
          and turn_idx >= max(1, int(turn_limit * 0.70))
      ):
        verify_prompt_sent = True
        await self.session.log(
            f"verify_loop: 70% prompt at turn {turn_idx}/{turn_limit}"
        )
        self.messages[-1]["content"] += f"\n{VERIFY_LOOP_PROMPT}"
      if (
          verify_loop_enabled()
          and verify_prompt_sent
          and not verify_mid_checked
          and verify_repairs < VERIFY_LOOP_MAX_REPAIRS
          and turn_limit > 0
          and turn_idx >= max(1, int(turn_limit * 0.84))
      ):
        verify_mid_checked = True
        v_status, v_msg = await self.run_verify_loop_check(start_epoch)
        if v_status in ("fail", "missing"):
          verify_repairs += 1
          await self.session.log(
              f"verify_loop: mid-run repair {verify_repairs}/{VERIFY_LOOP_MAX_REPAIRS}"
              f" ({v_status})"
          )
          self.messages[-1]["content"] += (
              f"\n[VERIFY_LOOP REPAIR {verify_repairs}/{VERIFY_LOOP_MAX_REPAIRS}]\n"
              f"{v_msg}\nFix every FAIL, missing helper, or missing unit"
              " immediately and re-run verify.py."
          )
        elif v_status == "pass":
          await self.session.log(
              f"verify_loop: mid-run pass at turn {turn_idx}/{turn_limit}"
          )
          if "Units sanity issues:" in v_msg:
            self.messages[-1]["content"] += f"\n[VERIFY_LOOP units note]\n{v_msg}"
      if (
          submit_smoke_enabled()
          and smoke_repairs < SUBMIT_SMOKE_MAX_REPAIRS
          and turn_limit > 0
          and turn_idx in {
              max(1, int(turn_limit * 0.82)),
              max(1, turn_limit - 5),
              max(1, turn_limit - 2),
          }
      ):
        smoke_status, smoke_msg = await self.run_submit_smoke(start_epoch)
        if smoke_status == "fail":
          smoke_repairs += 1
          await self.session.log(
              f"submit_smoke: mid-run FAIL round {smoke_repairs}/{SUBMIT_SMOKE_MAX_REPAIRS}"
          )
          self.messages[-1]["content"] += (
              f"\n[SUBMIT_SMOKE REPAIR {smoke_repairs}/{SUBMIT_SMOKE_MAX_REPAIRS}]\n"
              f"{smoke_msg}\nFix this execution/validation failure immediately"
              " so your submitted script executes cleanly."
          )
      if self._pending_images:
        imgs = list(self._pending_images)
        self._pending_images.clear()
        blocks: list[dict[str, Any]] = [
            {
                "type": "image_url",
                "image_url": {"url": f"data:{mime};base64,{b64}"},
            }
            for _, mime, b64 in imgs
        ]
        paths = ", ".join(p for p, _, _ in imgs)
        blocks.append({
            "type": "text",
            "text": f"Attached image(s) from read_file: {paths}.",
        })
        self.messages.append({"role": "user", "content": blocks})
      if self.prompt_tokens > self.compact_at():
        if await self.compact():
          turn_notice_sent = False

  async def finish(self, why: str) -> str:
    """Prompts the model for a final summary without tools when time is up.

    Args:
      why: Reason string prepended to the wrap-up prompt.

    Returns:
      The final summary text, falling back to `self.session.final_message`.
    """
    wrap_up = (
        f"{why} Stop working now and answer with your final "
        "summary: what you delivered, where, and the key results."
    )
    if self.messages and self.messages[-1]["role"] == "user":
      self.messages[-1] = {
          "role": "user",
          "content": merge_user_content(
              self.messages[-1].get("content"), wrap_up
          ),
      }
    else:
      self.messages.append({"role": "user", "content": wrap_up})
    left = self.session.time_left()
    # the summary call gets taskbridge.time_share(left, 30) seconds, and at
    # least 5
    reserve = (
        0 if left is None else left - max(5, taskbridge.time_share(left, 30))
    )
    try:
      text = visible(
          (
              await self.complete(tool_choice="none", reserve=reserve, head="")
          ).text
      )
    except (CutOff, openai.OpenAIError, OutOfTime):
      text = ""
    return text or self.session.final_message

  async def connect_mcp(self) -> str:
    """Connects to the task's MCP servers and registers their tools.

    Exposes a small set of MCP tools directly as OpenAI functions; for larger
    tool sets, lists their names in the system prompt and exposes `mcp_find`
    and `mcp_call`.

    Returns:
      The system-prompt section describing the available MCP tools.
    """
    for spec in self.session.mcp_servers:
      server = MCPServer(self.session, spec)
      try:
        await server.start()
      except (taskbridge.TaskError, RuntimeError, ValueError) as exc:
        await self.session.log(f"MCP server {server.name} unavailable: {exc}")
        continue
      for t in server.tools:
        name = re.sub(r"[^A-Za-z0-9_-]", "_", f"{server.name}__{t['name']}")
        self.mcp[unique_name(name, self.mcp)] = (server, t)
      await self.session.log(
          f"MCP server {server.name}: {len(server.tools)} tools"
      )
    if not self.mcp:
      return ""
    functions = [
        {
            "type": "function",
            "function": {
                "name": name,
                "description": (t.get("description") or t["name"])[:1024],
                "parameters": (
                    {
                        k: v
                        for k, v in (t.get("inputSchema") or {}).items()
                        if k != "$schema"
                    }
                    or {"type": "object", "properties": {}}
                ),
            },
        }
        for name, (_, t) in self.mcp.items()
    ]
    if (
        len(json.dumps(functions)) <= DIRECT_MCP_CHARS
        and len(self.tools) + len(functions) <= MAX_TOOLS
    ):
      self.tools += functions
      return MCP_DIRECT
    self.tools += MCP_TOOLS
    servers: dict[str, list[str]] = {}
    for name, (server, _) in self.mcp.items():
      servers.setdefault(server.name, []).append(name)
    return MCP_CATALOG.format(
        catalog="\n".join(
            f"{s}: {', '.join(names)}" for s, names in servers.items()
        )
    )

  def find_mcp(self, query: str) -> str:
    """Finds MCP tools matching `query` and formats their schemas.

    Returns as many matching tool schemas as fit within `TOOL_RESULT_CHARS`
    (always at least one, without truncating any individual schema).

    Args:
      query: Tool name or search keywords.

    Returns:
      Formatted descriptions and JSON parameter schemas of matching tools.
    """
    words = [w for w in re.split(r"[^a-z0-9]+", query.lower()) if w]

    def score(item):
      name, (_, t) = item
      text = f"{name} {t.get('description') or ''}".lower()
      return (
          (query == name) * 100
          + sum(w in name.lower() for w in words) * 3
          + sum(w in text for w in words)
      )

    best = [
        item
        for item in sorted(self.mcp.items(), key=score, reverse=True)[:8]
        if score(item) > 0
    ]
    if not best:
      return (
          f"no tool matches {query!r}; the names are listed in the system"
          " prompt"
      )
    found = [
        f"{name}: {(t.get('description') or '')[:400]}\nparameters:"
        f" {json.dumps(t.get('inputSchema') or {})}"
        for name, (_, t) in best
    ]
    while len(found) > 1 and len("\n\n".join(found)) > TOOL_RESULT_CHARS:
      found.pop()
    return "\n\n".join(found)

  async def complete(
      self,
      tool_choice: str = "auto",
      reserve: float | None = None,
      head: str | None = None,
  ) -> Reply:
    """Streams one model completion with retries and context-limit recovery.

    Stops streaming `reserve` seconds before the task deadline. Automatically
    adapts token limit parameters, shrinks output ceilings, or compacts the
    conversation when the endpoint reports a context-length error.

    Args:
      tool_choice: OpenAI `tool_choice` value (`"auto"` or `"none"`).
      reserve: Seconds before the task deadline at which to cut off the call.
      head: Prefix text from a prior length-truncated reply, if continuing.

    Returns:
      The completed `Reply` object.

    Raises:
      OutOfTime: If a transient error occurs and there is not enough time left
        to wait and retry.
      CutOff: If the response is still streaming when `reserve` is reached.
      openai.APIError: If a non-retryable API error occurs or retries are
        exhausted.
      StreamCut: If every stream, retries included, ends without a finish
        reason.
    """
    reserve = self.finish_margin if reserve is None else reserve
    waits = iter(RETRY_WAITS)
    while True:
      try:
        reply = await self.stream(self.messages, tool_choice, reserve, head)
        if reply.finish is None:
          raise StreamCut("the stream ended without a finish reason")
        await self.record(reply)
        return reply
      except openai.APIStatusError as exc:
        if exc.status_code == 400 and await self.remedy(str(exc)):
          continue
        if not (exc.status_code in (408, 409, 429) or exc.status_code >= 500):
          raise
        failure = exc
      except StreamBadRequest as exc:
        if await self.remedy(str(exc)):
          continue
        raise
      # a connection error, a timeout, or a stream that errored or ended early
      except (openai.APIError, StreamCut) as exc:
        failure = exc
      wait = next(waits, None)
      if wait is None:
        raise failure
      left = self.session.time_left()
      if left is not None and left - wait < reserve:
        await self.session.log(
            f"model call failed ({str(failure)[:300]}); no time left to wait"
            f" {wait}s"
        )
        raise OutOfTime(str(failure)[:300]) from failure
      await self.session.log(
          f"model call failed ({str(failure)[:300]}); again in {wait}s"
      )
      await asyncio.sleep(wait)

  async def remedy(self, error: str) -> bool:
    """Adjusts request parameters for the next call after a bad request.

    Args:
      error: The error message returned by a 400 response or stream failure.

    Returns:
      True if the request parameters were adjusted and the call can be retried.
    """
    if CONTEXT_FULL.search(error):
      # The conversation does not fit. Try in this order:
      # 1. fewer output tokens, when the error shows that alone makes room
      #    (restored as the prompt shrinks);
      # 2. compact() what the model has already read;
      # 3. fewer output tokens anyway, when the error did not give the
      #    prompt's size;
      # 4. cut_unread(), the tool results the model has not read yet.
      sent, measured = self.max_output, self.learn_context(error)
      if (
          measured
          and self.room() >= MIN_OUTPUT
          and self.output_limit() < sent
      ):
        return True
      return bool(
          await self.compact(force=True)
          or (not measured and self.output_limit() < sent)
          or self.cut_unread()
      )
    return (
        self.use_responses(error)
        or self.use_max_tokens(error)
        or self.drop_effort(error)
        or self.shrink_output(error)
        or self.drop_images(error)
    )

  def drop_images(self, error: str) -> bool:
    """Strips inline image blocks and disables vision reading on 400 errors.

    Args:
      error: Error message string from a 400 `APIStatusError`.

    Returns:
      `True` if inline images were present and removed so the request can
      retry text-only.
    """
    has_images = bool(self._pending_images) or any(
        m.get("role") == "user"
        and isinstance(m.get("content"), list)
        and any(
            isinstance(b, dict) and b.get("type") == "image_url"
            for b in m["content"]
        )
        for m in self.messages
    )
    if not has_images or not IMAGE_UNSUPPORTED.search(error):
      return False
    self._pending_images.clear()
    self.vision_disabled = True
    for i, t in enumerate(self.tools):
      fn = t.get("function")
      if isinstance(fn, dict) and fn.get("name") == "read_file":
        self.tools[i] = {
            **t,
            "function": {
                **fn,
                "description": "Read a text file from the task container.",
            },
        }
      elif t.get("name") == "read_file":
        self.tools[i] = {
            **t,
            "description": "Read a text file from the task container.",
        }
    for m in self.messages:
      if m.get("role") != "user" or not isinstance(m.get("content"), list):
        continue
      if not any(
          isinstance(b, dict) and b.get("type") == "image_url"
          for b in m["content"]
      ):
        continue
      texts = [
          b.get("text", "")
          for b in m["content"]
          if isinstance(b, dict) and b.get("type") == "text" and b.get("text")
      ]
      note = "[image omitted; inspect via python3/bash]"
      joined = "\n".join(texts)
      m["content"] = f"{joined}\n{note}" if joined else note
    self.prompt_tokens = self.estimate_prompt_tokens()
    return True

  def use_responses(self, error: str) -> bool:
    """Switches to the Responses API if a Chat Completions 400 points there.

    Args:
      error: Error message string from a 400 `APIStatusError`.

    Returns:
      `True` if calls now go to the Responses API.
    """
    if self.responses or not RESPONSES_ONLY.search(error):
      return False
    self.responses = True
    return True

  def use_max_tokens(self, error: str) -> bool:
    """Switches to `max_tokens` if `error` rejects `max_completion_tokens`.

    Args:
      error: Error message string from a 400 `APIStatusError`.

    Returns:
      `True` if the token limit parameter was switched to `max_tokens`.
    """
    if (
        self.token_limit != "max_completion_tokens"
        or "max_completion_tokens" not in error
        or not UNSUPPORTED.search(error)
    ):
      return False
    self.token_limit = "max_tokens"
    return True

  def drop_effort(self, error: str) -> bool:
    """Stops sending `reasoning_effort` once an endpoint refuses it.

    A model without reasoning, or a server that does not know the parameter,
    answers `400` naming it (`reasoning.effort` on the Responses API).

    Args:
      error: Error message string from a 400 `APIStatusError`.

    Returns:
      `True` if `reasoning_effort` was being sent and is now dropped.
    """
    if not self.effort or not re.search(r"reasoning[._]effort", error):
      return False
    self.effort = {}
    return True

  def shrink_output(self, error: str) -> bool:
    """Lowers `output_ceiling` when `error` indicates a smaller output limit.

    Args:
      error: Error message string from a 400 `APIStatusError`.

    Returns:
      `True` if `output_ceiling` was reduced, else `False`.
    """
    if UNSUPPORTED.search(error):
      return False
    limit = re.search(r"(\d+)\s*\(exclusive\)", error)
    stated = re.search(
        r"at most (\d+)|(\d+), which is the maximum|maximum (?:allowed"
        r" )?(?:number of )?(?:output|"
        r"completion) tokens (?:is |of )?(\d+)",
        error,
        re.I,
    )
    if limit:
      new = int(limit.group(1)) - 1
    elif stated:
      new = int(next(g for g in stated.groups() if g))
    elif re.search(
        r"max_?(completion_)?tokens|maxOutputTokens|output tokens", error, re.I
    ):
      new = self.max_output // 2
    else:
      return False
    if new >= self.max_output or new < MIN_OUTPUT:
      return False
    self.output_ceiling = new
    return True

  def learn_context(self, error: str) -> bool:
    """Extracts context window and prompt token counts from `error`.

    Args:
      error: Error message string from a context-length `APIStatusError`.

    Returns:
      `True` if both `context_window` and `prompt_tokens` are now known.
    """
    window, prompt = WINDOW_RE.search(error), PROMPT_RE.search(error)
    if window:
      self.context_window = int(next(g for g in window.groups() if g))
    if prompt:
      self.prompt_tokens = int(next(g for g in prompt.groups() if g))
    return bool(prompt and self.context_window)

  def room(self) -> int | None:
    """Returns remaining output token capacity in the known context window.

    Returns:
      Available tokens beside the prompt, or `None` if the window size is
      unknown.
    """
    return (
        self.context_window - self.prompt_tokens - CONTEXT_MARGIN
        if self.context_window
        else None
    )

  def output_limit(self) -> int:
    """Computes the max output tokens to request on the next completion call.

    Returns:
      `output_ceiling`, clamped down to `room()` when known (never below
      `MIN_OUTPUT`).
    """
    room = self.room()
    return (
        self.output_ceiling
        if room is None
        else max(MIN_OUTPUT, min(self.output_ceiling, room))
    )

  def compact_at(self) -> int:
    """Returns the prompt token threshold at which to trigger compaction.

    Returns:
      `COMPACT_AT_TOKENS`, or a lower threshold when the known context window
      requires more room for output.
    """
    if not self.context_window:
      return COMPACT_AT_TOKENS
    room = min(self.output_ceiling, self.context_window // 2)
    return max(
        self.context_window // 4,
        min(COMPACT_AT_TOKENS, self.context_window - room - CONTEXT_MARGIN),
    )

  def estimate_prompt_tokens(self) -> int:
    """Estimates prompt token count from text JSON length plus image blocks.

    Skips `output_items`, which repeat a Responses API turn's text and calls
    plus encrypted reasoning whose length does not track its token count, and
    counts each inline image block at `IMAGE_EST_TOKENS`.

    Returns:
      Estimated number of tokens in `self.messages`.
    """
    chars, imgs = 0, 0
    for m in self.messages:
      c, i = message_tokens(m)
      chars += c
      imgs += i
    return chars // 4 + imgs

  async def stream(
      self,
      messages: list[dict[str, Any]],
      tool_choice: str,
      reserve: float,
      head: str | None = None,
  ) -> Reply:
    """Streams a single chat completion call up to `reserve` seconds before end.

    If `head` is provided and the stream is cut off or cancelled, updates
    `self.session.final_message` with `visible(head + reply.text)`.

    Args:
      messages: Conversation message list to send.
      tool_choice: OpenAI `tool_choice` setting (`"auto"` or `"none"`).
      reserve: Seconds to hold back before the session deadline.
      head: Prefix text from an earlier truncated response, or `None`.

    Returns:
      The accumulated `Reply` instance.

    Raises:
      CutOff: If the stream times out at `left - reserve`.
      asyncio.CancelledError: If the task is cancelled during streaming.
    """
    left = self.session.time_left()
    self.max_output = self.output_limit()
    reply = Reply()

    async def read():
      if self.responses:
        await self.respond(reply, messages, tool_choice)
        return
      stream = await client.chat.completions.create(
          model=MODEL,
          messages=marked(messages),
          tools=self.tools,
          tool_choice=tool_choice,
          stream=True,
          stream_options={"include_usage": True},
          **self.effort,
          **{self.token_limit: self.max_output},
      )
      async for chunk in stream:
        reply.usage = chunk.usage or reply.usage
        if not chunk.choices:
          continue
        delta = chunk.choices[0].delta
        reply.finish = chunk.choices[0].finish_reason or reply.finish
        reply.text += delta.content or ""
        reply.reasoning += (
            getattr(delta, "reasoning_content", None)
            or getattr(delta, "reasoning", None)
            or ""
        )
        reply.extra = merged(reply.extra, extra_fields(delta, DELTA_FIELDS))
        for part in delta.tool_calls or []:
          reply.add_call(part)

    try:
      await asyncio.wait_for(read(), None if left is None else left - reserve)
    except (asyncio.TimeoutError, asyncio.CancelledError) as exc:
      if head is not None:
        self.session.final_message = (
            visible(head + reply.text) or self.session.final_message
        )
      if isinstance(exc, asyncio.CancelledError):
        raise
      raise CutOff() from None
    except openai.APIError as exc:
      # the SDK raises an error sent inside a chat stream as an APIError
      said = {
          "message": getattr(exc, "message", None) or str(exc),
          "type": getattr(exc, "type", None),
          "code": getattr(exc, "code", None),
      }
      if isinstance(exc, openai.APIStatusError) or isinstance(
          stream_error(said), StreamCut
      ):
        raise
      raise StreamBadRequest(said["message"]) from exc
    for n, call in reply.calls.items():
      call["id"] = call["id"] or f"call_{n}_{len(self.messages)}"
      # some open models leak chat-template tokens into it
      call["name"] = call["name"].split("<|")[0].strip()
    return reply

  async def respond(
      self, reply: Reply, messages: list[dict[str, Any]], tool_choice: str
  ) -> None:
    """Streams a single Responses API call into `reply`.

    Keeps the conversation in Chat Completions format and converts it on each
    call via `response_input`. Because `store=False`, each response's output
    items (including encrypted reasoning) are saved and echoed back on
    subsequent turns. If the stream ends before `response.completed` or
    `response.incomplete`, `reply.finish` remains `None` so the call is retried.

    Args:
      reply: The `Reply` to populate as events arrive.
      messages: Conversation message list to send.
      tool_choice: `"auto"` or `"none"`.

    Raises:
      StreamCut: If the stream reports a transient error.
      StreamBadRequest: If the stream reports a non-retryable bad request.
    """
    effort = self.effort.get("reasoning_effort")
    stream = await client.responses.create(
        model=MODEL,
        input=response_input(messages),
        tools=[
            {"type": "function", **t["function"], "strict": False}
            for t in self.tools
        ],
        tool_choice=tool_choice,
        stream=True,
        store=False,
        include=["reasoning.encrypted_content"],
        max_output_tokens=self.max_output,
        **({"reasoning": {"effort": effort}} if effort else {}),
    )
    async for event in stream:
      kind = getattr(event, "type", "")
      if kind == "response.output_text.delta":
        reply.text += event.delta or ""
      elif kind in ("error", "response.failed"):
        raise stream_error(
            getattr(getattr(event, "response", None), "error", None) or event
        )
      elif kind in ("response.completed", "response.incomplete"):
        done = event.response
        items = [i.model_dump(exclude_none=True) for i in done.output or []]
        reply.extra = {"output_items": items}
        reply.text = "".join(
            part.get("text", "")
            for item in items
            if item.get("type") == "message"
            for part in item.get("content") or []
            if part.get("type") == "output_text"
        )
        for item in items:
          if item.get("type") == "function_call":
            reply.calls[len(reply.calls)] = {
                "id": item.get("call_id") or "",
                "name": item.get("name") or "",
                "arguments": item.get("arguments") or "",
                "extra": {},
                "function_extra": {},
            }
        reply.usage = chat_usage(done.usage)
        reason = getattr(done.incomplete_details, "reason", None)
        if kind == "response.completed":
          reply.finish = "tool_calls" if reply.calls else "stop"
        else:
          reply.finish = reason if reason == "content_filter" else "length"

  async def record(self, reply: Reply) -> None:
    """Updates `prompt_tokens` from `reply` and reports token usage.

    Args:
      reply: Completed `Reply` from `stream()`.
    """
    if reply.usage is None:
      self.prompt_tokens = self.estimate_prompt_tokens()
      return
    self.prompt_tokens = reply.usage.prompt_tokens or 0
    await self.report(reply)

  async def report(self, reply: Reply) -> None:
    """Reports token usage from `reply` to the evaluator session if present.

    Args:
      reply: Completed `Reply` whose `usage` should be reported.
    """
    usage = reply.usage
    if usage is None:
      return
    cached = (
        getattr(
            getattr(usage, "prompt_tokens_details", None), "cached_tokens", 0
        )
        or 0
    )
    await self.session.usage(
        MODEL, usage.prompt_tokens or 0, usage.completion_tokens or 0, cached
    )

  async def run_tool(self, name: str, args: dict[str, Any]) -> str:
    """Dispatches a tool call by `name` and returns its clipped text output.

    Args:
      name: Tool function name (`bash`, `read_file`, `write_file`, `edit_file`,
        `mcp_find`, `mcp_call`, or a direct MCP tool name).
      args: Parsed tool arguments dictionary.

    Returns:
      The tool output or error string.
    """
    await self.session.log(f"{name} {json.dumps(args)[:400]}")
    try:
      if name == "mcp_call":
        name, args = str(args.get("tool", "")), args.get("arguments") or {}
        args = json.loads(args) if isinstance(args, str) else args
        if name not in self.mcp:
          return f"error: no tool named {name!r}; use mcp_find"
      if name in self.mcp:
        server, t = self.mcp[name]
        return clip(await server.call(t["name"], args))
      if name == "mcp_find":
        return self.find_mcp(str(args.get("query", "")))
      handler = {
          "bash": self.bash,
          "read_file": self.read_file,
          "write_file": self.write_file,
          "edit_file": self.edit_file,
      }.get(name)
      return (
          clip(await handler(**args))
          if handler
          else f"error: there is no tool named {name}"
      )
    except taskbridge.TaskError as exc:
      return f"error: {exc}"
    except (
        AttributeError,
        KeyError,
        TypeError,
        ValueError,
        RuntimeError,
    ) as exc:
      return f"error: {type(exc).__name__}: {exc}"

  def path(self, path: str) -> str:
    """Resolves `path` relative to `self.session.workdir` if not absolute.

    Args:
      path: Absolute or workdir-relative file path.

    Returns:
      The resolved container path string.
    """
    return (
        path
        if path.startswith("/")
        else posixpath.join(self.session.workdir, path)
    )

  async def bash(self, command: str, timeout_sec: int = 120) -> str:
    """Executes `command` with bash in the task container.

    Args:
      command: Shell command string to run.
      timeout_sec: Timeout in seconds, cut to end before the time kept for the
        final summary.

    Returns:
      Formatted exit code and command output string.
    """
    cap = int(self.session.limits.get("exec_timeout_sec") or 600)
    left = self.session.time_left()
    if left is not None:
      cap = min(cap, max(1, int(left - self.finish_margin)))
    result = await self.session.exec(
        command, taskbridge.positive_int(timeout_sec, 120, cap)
    )
    note = " (timed out)" if result.get("timed_out") else ""
    return (
        "exit code"
        f" {result['exit_code']}{note}\n{result['output'] or '(no output)'}"
    )

  async def read_file(self, path: str) -> str:
    """Reads a UTF-8 text file from `path` in the task container.

    Args:
      path: File path inside the task container.

    Returns:
      Decoded file contents, or a notice if the file is binary or empty.
    """
    data = await self.session.read_file(self.path(path))
    mime = detect_image_mime(data)
    if mime and vision_read_enabled():
      if self.vision_disabled:
        return (
            f"{path} is an image ({mime}, {len(data)} bytes), but image"
            " viewing is not supported by this endpoint; inspect metadata or"
            " analyze it with bash (python3/PIL)."
        )
      if len(data) > MAX_IMAGE_BYTES:
        return (
            f"{path} is an image ({mime}, {len(data)} bytes) exceeding the"
            f" {MAX_IMAGE_BYTES // 1_000_000} MB inline limit; resize or crop"
            " it with python3/PIL via bash before reading."
        )
      b64 = base64.b64encode(data).decode("ascii")
      self._pending_images.append((path, mime, b64))
      return (
          f"Loaded image {path} ({mime}, {len(data)} bytes); attached in the"
          " next user message for visual inspection."
      )
    if b"\0" in data[:8192]:
      return (
          f"{path} is a binary file ({len(data)} bytes); inspect it with bash"
          " (python3, unzip -l, ...)"
      )
    return data.decode("utf-8", "replace") or "(empty file)"

  async def collect_deliverable_inventory(self, start_epoch: int) -> str:
    """Runs a silent read-only deliverable inventory inside the task container.

    Args:
      start_epoch: Unix epoch timestamp captured when `Agent.run()` started.

    Returns:
      A compact `[Deliverable inventory check (auto)]` block, or `""` when
      disabled, near timeout, or unavailable.
    """
    if not exit_inventory_enabled() or not hasattr(self.session, "exec"):
      return ""
    left = self.session.time_left()
    if left is not None and left < self.finish_margin + 20:
      return ""
    skip_helpers = (
        "1" if (verify_loop_enabled() or submit_smoke_enabled()) else "0"
    )
    cmd = (
        "python3 -c "
        f"{shlex.quote(EXIT_INVENTORY_SCRIPT)} "
        f"{shlex.quote(self.session.workdir)} {int(start_epoch)} {skip_helpers}"
    )
    try:
      result = await self.session.exec(cmd, EXIT_INVENTORY_TIMEOUT_SEC)
    except Exception:  # pylint: disable=broad-exception-caught
      return ""
    if not isinstance(result, dict) or result.get("timed_out"):
      return ""
    out = (result.get("output") or "").strip()
    if not out or result.get("exit_code") != 0:
      return ""
    if len(out) > EXIT_INVENTORY_MAX_CHARS:
      return out[: EXIT_INVENTORY_MAX_CHARS - 20] + "\n[... truncated ...]"
    return out

  async def check_output_presence(self, start_epoch: int) -> bool | None:
    """Checks whether any created/updated deliverable exists in output dirs."""
    if not submit_smoke_enabled() or not hasattr(self.session, "exec"):
      return None
    left = self.session.time_left()
    if left is not None and left < self.finish_margin + 15:
      return None
    cmd = (
        "python3 -c "
        f"{shlex.quote(SUBMIT_SMOKE_CHECK_SCRIPT)} "
        f"{shlex.quote(self.session.workdir)} {int(start_epoch)}"
    )
    try:
      result = await self.session.exec(cmd, 12)
    except Exception:  # pylint: disable=broad-exception-caught
      return None
    if (
        not isinstance(result, dict)
        or result.get("timed_out")
        or result.get("exit_code") != 0
    ):
      return None
    out = (result.get("output") or "").strip()
    if not out:
      return None
    try:
      data = json.loads(out.splitlines()[-1])
    except Exception:  # pylint: disable=broad-exception-caught
      return None
    if not isinstance(data, dict) or "has_output" not in data:
      return None
    return bool(data["has_output"])

  async def run_submit_smoke(self, start_epoch: int) -> tuple[str, str]:
    """Executes submitted executable deliverables inside the task container."""
    if not submit_smoke_enabled() or not hasattr(self.session, "exec"):
      return ("none", "")
    left = self.session.time_left()
    if left is not None and left < self.finish_margin + 20:
      return ("none", "")
    cmd = (
        "python3 -c "
        f"{shlex.quote(SUBMIT_SMOKE_RUN_SCRIPT)} "
        f"{shlex.quote(self.session.workdir)} {int(start_epoch)}"
    )
    try:
      result = await self.session.exec(cmd, SUBMIT_SMOKE_TIMEOUT_SEC)
    except Exception:  # pylint: disable=broad-exception-caught
      return ("none", "")
    if not isinstance(result, dict):
      return ("none", "")
    if result.get("timed_out"):
      return (
          "fail",
          f"Executable smoke timed out after {SUBMIT_SMOKE_TIMEOUT_SEC}s.",
      )
    out = (result.get("output") or "").strip()
    if not out or result.get("exit_code") != 0:
      return ("none", "")
    try:
      data = json.loads(out.splitlines()[-1])
    except Exception:  # pylint: disable=broad-exception-caught
      return ("none", "")
    status = str(data.get("status") or "none")
    if status == "none":
      return ("none", "")
    target = str(data.get("target") or "")
    exit_code = data.get("exit_code", 0)
    detail = str(data.get("detail") or "").strip()
    msg = f"Target: {target} (exit_code={exit_code})"
    if detail:
      msg += f"\n{detail}"
    if len(msg) > SUBMIT_SMOKE_MAX_CHARS:
      msg = msg[: SUBMIT_SMOKE_MAX_CHARS - 20] + "\n[... truncated ...]"
    return (status, msg)

  async def run_verify_loop_check(self, start_epoch: int) -> tuple[str, str]:
    """Runs verify.py and deterministic units/requirements checks."""
    if not verify_loop_enabled() or not hasattr(self.session, "exec"):
      return ("none", "")
    left = self.session.time_left()
    if left is not None and left < self.finish_margin + 20:
      return ("none", "")
    cmd = (
        "python3 -c "
        f"{shlex.quote(VERIFY_LOOP_RUN_SCRIPT)} "
        f"{shlex.quote(self.session.workdir)} {int(start_epoch)}"
    )
    try:
      result = await self.session.exec(cmd, VERIFY_LOOP_TIMEOUT_SEC)
    except Exception:  # pylint: disable=broad-exception-caught
      return ("none", "")
    if not isinstance(result, dict):
      return ("none", "")
    if result.get("timed_out"):
      return (
          "fail",
          f"VERIFY_LOOP runner timed out after {VERIFY_LOOP_TIMEOUT_SEC}s.",
      )
    out = (result.get("output") or "").strip()
    if not out or result.get("exit_code") != 0:
      return ("none", "")
    try:
      data = json.loads(out.splitlines()[-1])
    except Exception:  # pylint: disable=broad-exception-caught
      return ("none", "")
    status = str(data.get("status") or "none")
    lines: list[str] = []
    if data.get("req_ok"):
      lines.append(
          f"requirements.json: OK ({data.get('req_count', 0)} items)"
      )
    else:
      lines.append(
          "requirements.json: MISSING/INVALID"
          f" ({data.get('req_err') or 'not found'})"
      )
    if not data.get("verify_found"):
      lines.append("verify.py: NOT FOUND in created/updated files")
    else:
      v_path = data.get("verify_path") or "verify.py"
      v_exit = data.get("exit_code", 1)
      v_pass = data.get("pass_count", 0)
      v_fail = data.get("fail_count", 0)
      lines.append(
          f"verify.py ({v_path}): exit_code={v_exit}, PASS={v_pass},"
          f" FAIL={v_fail}"
      )
      out_tail = str(data.get("output_tail") or "").strip()
      if out_tail and (
          v_exit != 0 or v_fail > 0 or (v_pass == 0 and v_fail == 0)
      ):
        lines.append(f"verify.py output:\n{out_tail}")
    units_issues = data.get("units_issues") or []
    if units_issues:
      lines.append(
          "Units sanity issues:\n"
          + "\n".join(f"- {issue}" for issue in units_issues)
      )
    msg = "\n".join(lines)
    if len(msg) > VERIFY_LOOP_MAX_CHARS:
      msg = msg[: VERIFY_LOOP_MAX_CHARS - 20] + "\n[... truncated ...]"
    return (status, msg)

  async def write_file(
      self, path: str, content: str, append: bool = False
  ) -> str:
    """Writes or appends `content` to `path` in the task container.

    Args:
      path: Destination file path inside the task container.
      content: Text content to write.
      append: Whether to append to the file instead of overwriting.

    Returns:
      Confirmation string with the resulting file size in bytes.
    """
    size = await self.session.write_file(
        self.path(path), content, append=bool(append)
    )
    return f"{path} now holds {size} bytes"

  async def edit_file(
      self, path: str, old_text: str, new_text: str, replace_all: bool = False
  ) -> str:
    """Replaces `old_text` with `new_text` in `path` inside the task container.

    Args:
      path: Target file path inside the task container.
      old_text: Substring to search for.
      new_text: Replacement string.
      replace_all: Whether to replace all occurrences instead of requiring one.

    Returns:
      Confirmation string or an error message if `old_text` is missing or
      ambiguous.
    """
    text = (await self.session.read_file(self.path(path))).decode("utf-8")
    count = text.count(old_text) if old_text else 0
    if count == 0:
      return f"error: old_text was not found in {path}"
    if count > 1 and not replace_all:
      return (
          f"error: old_text occurs {count} times in {path}; add context to make"
          " it unique, or set replace_all"
      )
    await self.session.write_file(
        self.path(path),
        text.replace(old_text, new_text, -1 if replace_all else 1),
    )
    return f"replaced {count if replace_all else 1} occurrence(s) in {path}"

  def unread(self) -> list[dict[str, Any]]:
    """Returns tool result messages appended after the last assistant turn.

    Returns:
      List of unread `"tool"` role message dictionaries.
    """
    last = max(
        (n for n, m in enumerate(self.messages) if m["role"] == "assistant"),
        default=0,
    )
    return [m for m in self.messages[last:] if m["role"] == "tool"]

  async def compact(self, force: bool = False) -> bool:
    """Compacts conversation history without modifying unread tool results.

    First truncates older read tool outputs (keeping `KEEP_RECENT_RESULTS`
    unless `force` is `True`). If that is insufficient, summarizes older turns
    via a model call. Claude's thinking blocks stay on the kept turns: a block's
    signature does not depend on the turns before it, and Claude refuses a tool
    loop whose newest turn lost its block.

    Args:
      force: Whether compaction was triggered by a context-full error.

    Returns:
      `True` if any tool results were truncated or turns were summarized.
    """
    unread = {id(m) for m in self.unread()}
    last_asst = max(
        (n for n, m in enumerate(self.messages) if m["role"] == "assistant"),
        default=-1,
    )
    results = [
        (n, m) for n, m in enumerate(self.messages) if m["role"] == "tool"
    ]
    img_msgs = [
        (n, m)
        for n, m in enumerate(self.messages)
        if m["role"] == "user"
        and isinstance(m.get("content"), list)
        and any(
            isinstance(b, dict) and b.get("type") == "image_url"
            for b in m["content"]
        )
    ]
    # with `force`, the endpoint's own count of the prompt wins when it is
    # larger: the estimate can run low
    cuts, img_cuts, size = [], [], max(
        self.estimate_prompt_tokens(), self.prompt_tokens if force else 0
    )
    for n, m in img_msgs if force else img_msgs[:-KEEP_RECENT_IMAGES]:
      if force and self.context_window and size <= self.compact_at():
        break
      if n > last_asst:
        continue
      n_imgs = sum(
          1
          for b in m["content"]
          if isinstance(b, dict) and b.get("type") == "image_url"
      )
      texts = [
          b.get("text", "")
          for b in m["content"]
          if isinstance(b, dict) and b.get("type") == "text" and b.get("text")
      ]
      note = "[... older image removed to save context; read again if needed ...]"
      joined = "\n".join(texts)
      m["content"] = f"{joined}\n{note}" if joined else note
      size -= n_imgs * IMAGE_EST_TOKENS
      img_cuts.append(n)
    for n, m in results if force else results[:-KEEP_RECENT_RESULTS]:
      if force and self.context_window and size <= self.compact_at():
        break
      if (
          isinstance(m["content"], str)
          and len(m["content"]) > 600
          and id(m) not in unread
      ):
        size -= (len(m["content"]) - 400) // 4
        m["content"] = (
            m["content"][:400]
            + "\n[... removed to save context; run the tool again if needed"
            " ...]"
        )
        cuts.append(n)
    if cuts or img_cuts:
      if cuts:
        await self.session.log(f"context: cut {len(cuts)} old tool results")
      if img_cuts:
        await self.session.log(
            f"context: stripped {len(img_cuts)} old image messages"
        )
      self.prompt_tokens = self.estimate_prompt_tokens()
      if (
          not force
          or not self.context_window
          or self.prompt_tokens <= self.compact_at()
      ):
        return True
    cut = len(self.messages) - 6
    # the kept turns must start at an assistant turn so summary notes never
    # collide with an adjacent user turn or orphaned tool results
    while cut > 2 and self.messages[cut]["role"] != "assistant":
      cut -= 1
    if cut < 10:  # too few turns to be worth a notes call
      return bool(cuts or img_cuts)
    summary_prefix = list(self.messages[:cut])
    summary_prompt = build_summary_prompt()
    if summary_prefix and summary_prefix[-1]["role"] == "user":
      summary_prefix[-1] = {
          "role": "user",
          "content": merge_user_content(
              summary_prefix[-1].get("content"), summary_prompt
          ),
      }
    else:
      summary_prefix.append({"role": "user", "content": summary_prompt})
    try:
      notes = await self.stream(
          summary_prefix,
          "none",
          self.finish_margin,
      )
    except (openai.APIError, StreamCut, asyncio.TimeoutError) as exc:
      await self.session.log(
          f"context: notes failed ({str(exc)[:200] or 'out of time'})"
      )
      return bool(cuts or img_cuts)
    await self.report(notes)
    if notes.finish is None:
      await self.session.log(
          "context: the notes were cut short, so the turns are kept"
      )
      return bool(cuts or img_cuts)
    text = visible(notes.text)
    if not text:
      await self.session.log(
          "context: the notes came back empty, so the turns are kept"
      )
      return bool(cuts or img_cuts)
    if notes.finish == "length":
      text += "\n[the notes were cut off at the output limit]"
    self.messages = (
        self.messages[:2]
        + [{
            "role": "user",
            "content": (
                "Your notes on the work so far (earlier "
                "turns were removed to save context):\n"
                + text
            ),
        }]
        + self.messages[cut:]
    )
    await self.session.log(f"context: replaced {cut - 2} messages with notes")
    self.prompt_tokens = self.estimate_prompt_tokens()
    return True

  def cut_unread(self) -> bool:
    """Truncates unread tool results as a last resort when context is full.

    Clips each unread tool output exceeding `2 * UNREAD_KEEP` to an equal share
    of the remaining context window (or halves it when the window size is
    unknown).

    Returns:
      `True` if at least one unread tool result was shortened, else `False`.
    """
    unread = [m for m in self.unread() if len(m["content"]) > 2 * UNREAD_KEEP]
    if not unread:
      return False
    share = None
    if self.context_window:
      rest = (
          self.estimate_prompt_tokens()
          - sum(len(m["content"]) for m in unread) // 4
      )
      share = (self.compact_at() - rest) * 4 // len(unread)
    for m in unread:
      size = len(m["content"])
      # a share within 100 characters of the size would barely shrink it
      keep = size // 2 if share is None or share >= size - 100 else share
      m["content"] = clip(m["content"], max(UNREAD_KEEP, keep))
    self.prompt_tokens = self.estimate_prompt_tokens()
    return True


async def solve(session: taskbridge.Session) -> str:
  """Runs `Agent` on `session` and returns the final answer.

  Args:
    session: Active task session.

  Returns:
    The final summary string returned by the agent.
  """
  print(
      f"task: workdir {session.workdir}, model {MODEL},"
      f" {len(session.mcp_servers)} MCP server(s)",
      file=sys.stderr,
  )
  return await Agent(session).run()


if __name__ == "__main__":
  taskbridge.run(solve)
