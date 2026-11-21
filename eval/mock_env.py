"""Local offline mock OpenAI SSE, MCP, and PLE Protocol v1 evaluator testbed."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import dataclasses
import json
import os
import pathlib
import posixpath
import re
import secrets
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

import websockets

from eval.logging_utils import TrialRecord, utc_now_iso
from eval.pricing import ModelPricing, estimate_cost_usd
from eval.verifier_parser import parse_telemetry_from_transcript


@dataclasses.dataclass
class MockResponseSpec:
    """Scripted response returned by `MockOpenAIServer` for a completion request."""

    status: int = 200
    error_body: dict[str, Any] | None = None
    text: str = ""
    tool_calls: list[dict[str, Any]] = dataclasses.field(default_factory=list)
    finish_reason: str | None = None
    prompt_tokens: int = 120
    completion_tokens: int = 35
    cached_tokens: int = 0
    delay_sec: float = 0.0
    chunk_text: bool = True


ResponderFn = Callable[[dict[str, Any], int], MockResponseSpec]


async def _read_http_request(
    reader: asyncio.StreamReader,
) -> tuple[str, str, dict[str, str], bytes]:
    """Reads an HTTP/1.1 request line, headers, and full body."""
    raw_head = await reader.readuntil(b"\r\n\r\n")
    head_text = raw_head.decode("utf-8", errors="replace")
    lines = head_text.split("\r\n")
    parts = lines[0].split(" ", 2)
    method = parts[0] if len(parts) > 0 else "GET"
    target = parts[1] if len(parts) > 1 else "/"
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            headers[k.strip().lower()] = v.strip()

    body = b""
    if "chunked" in headers.get("transfer-encoding", "").lower():
        chunks: list[bytes] = []
        while True:
            size_line = (await reader.readline()).decode("ascii", errors="replace").strip()
            size = int(size_line.split(";", 1)[0], 16)
            if size == 0:
                await reader.readuntil(b"\r\n")
                break
            chunks.append(await reader.readexactly(size))
            await reader.readexactly(2)
        body = b"".join(chunks)
    elif "content-length" in headers:
        length = int(headers["content-length"])
        if length > 0:
            body = await reader.readexactly(length)
    return method, target, headers, body


class MockOpenAIServer:
    """Offline asyncio HTTP server speaking streamed OpenAI Chat Completions SSE."""

    def __init__(self, responder: ResponderFn) -> None:
        self._responder = responder
        self._server: asyncio.Server | None = None
        self.port: int = 0
        self.requests: list[dict[str, Any]] = []

    @property
    def base_url(self) -> str:
        """Returns the OpenAI-compatible base URL ending in `/v1`."""
        return f"http://127.0.0.1:{self.port}/v1"

    async def __aenter__(self) -> MockOpenAIServer:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        sock = self._server.sockets[0]
        self.port = int(sock.getsockname()[1])
        return self

    async def __aexit__(self, *_: Any) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    async def _handle(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            method, target, _headers, body = await _read_http_request(reader)
            if method != "POST" or not target.endswith("/chat/completions"):
                err = {"error": {"message": f"Unsupported {method} {target}"}}
                payload = json.dumps(err).encode()
                writer.write(
                    b"HTTP/1.1 404 Not Found\r\nContent-Type: application/json\r\n"
                    + f"Content-Length: {len(payload)}\r\nConnection: close\r\n\r\n".encode("ascii")
                    + payload
                )
                await writer.drain()
                return

            req = json.loads(body.decode("utf-8"))
            call_idx = len(self.requests)
            self.requests.append(req)
            spec = self._responder(req, call_idx)
            if spec.delay_sec > 0:
                await asyncio.sleep(spec.delay_sec)

            if spec.status != 200:
                err_payload = json.dumps(
                    spec.error_body
                    or {"error": {"message": f"Mock HTTP {spec.status}", "type": "mock_error"}}
                ).encode("utf-8")
                writer.write(
                    f"HTTP/1.1 {spec.status} Error\r\nContent-Type: application/json\r\n"
                    f"Content-Length: {len(err_payload)}\r\nConnection: close\r\n\r\n".encode(
                        "ascii"
                    )
                    + err_payload
                )
                await writer.drain()
                return

            writer.write(
                b"HTTP/1.1 200 OK\r\n"
                b"Content-Type: text/event-stream\r\n"
                b"Cache-Control: no-cache\r\n"
                b"Connection: close\r\n\r\n"
            )
            await writer.drain()

            model = str(req.get("model") or "mock-model")
            chunk_id = f"chatcmpl-mock-{call_idx}"
            created = int(time.time())

            def make_chunk(
                choices: list[dict[str, Any]],
                usage: dict[str, Any] | None = None,
            ) -> bytes:
                obj: dict[str, Any] = {
                    "id": chunk_id,
                    "object": "chat.completion.chunk",
                    "created": created,
                    "model": model,
                    "choices": choices,
                }
                if usage is not None:
                    obj["usage"] = usage
                return f"data: {json.dumps(obj)}\n\n".encode()

            if spec.text:
                parts = (
                    [spec.text[: len(spec.text) // 2], spec.text[len(spec.text) // 2 :]]
                    if spec.chunk_text and len(spec.text) > 1
                    else [spec.text]
                )
                for idx, part in enumerate(parts):
                    delta: dict[str, Any] = {"content": part}
                    if idx == 0:
                        delta["role"] = "assistant"
                    writer.write(
                        make_chunk([{"index": 0, "delta": delta, "finish_reason": None}])
                    )

            for tc_idx, tc in enumerate(spec.tool_calls):
                tc_id = str(tc.get("id") or f"call_mock_{call_idx}_{tc_idx}")
                tc_name = str(tc["name"])
                tc_args = str(tc["arguments"])
                arg_parts = (
                    [tc_args[: len(tc_args) // 2], tc_args[len(tc_args) // 2 :]]
                    if spec.chunk_text and len(tc_args) > 2
                    else [tc_args]
                )
                for p_idx, arg_part in enumerate(arg_parts):
                    fn_obj: dict[str, Any] = {"arguments": arg_part}
                    tc_delta: dict[str, Any] = {"index": tc_idx, "function": fn_obj}
                    if p_idx == 0:
                        tc_delta["id"] = tc_id
                        tc_delta["type"] = "function"
                        fn_obj["name"] = tc_name
                    writer.write(
                        make_chunk(
                            [
                                {
                                    "index": 0,
                                    "delta": {"tool_calls": [tc_delta]},
                                    "finish_reason": None,
                                }
                            ]
                        )
                    )

            finish = spec.finish_reason or ("tool_calls" if spec.tool_calls else "stop")
            writer.write(make_chunk([{"index": 0, "delta": {}, "finish_reason": finish}]))
            writer.write(
                make_chunk(
                    [],
                    usage={
                        "prompt_tokens": spec.prompt_tokens,
                        "completion_tokens": spec.completion_tokens,
                        "total_tokens": spec.prompt_tokens + spec.completion_tokens,
                        "prompt_tokens_details": {"cached_tokens": spec.cached_tokens},
                    },
                )
            )
            writer.write(b"data: [DONE]\n\n")
            await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()


class MockMCPServer:
    """Offline Streamable-HTTP MCP server for testing direct & catalog MCP modes."""

    def __init__(
        self,
        tools: list[dict[str, Any]],
        handlers: dict[str, Callable[[dict[str, Any]], str]],
    ) -> None:
        self.tools = tools
        self.handlers = handlers
        self.port: int = 0
        self._server: asyncio.Server | None = None
        self.calls: list[tuple[str, dict[str, Any]]] = []

    @property
    def url(self) -> str:
        """Returns the MCP server endpoint URL."""
        return f"http://127.0.0.1:{self.port}/mcp/"

    async def __aenter__(self) -> MockMCPServer:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0)
        self.port = int(self._server.sockets[0].getsockname()[1])
        return self

    async def __aexit__(self, *_: Any) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()

    async def _handle(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        try:
            _method, _target, _headers, body = await _read_http_request(reader)
            msg = json.loads(body.decode("utf-8"))
            rpc_method = msg.get("method")
            params = msg.get("params") or {}
            if "id" not in msg:
                writer.write(
                    b"HTTP/1.1 202 Accepted\r\nContent-Length: 0\r\n"
                    b"Mcp-Session-Id: mock-mcp-1\r\nConnection: close\r\n\r\n"
                )
                await writer.drain()
                return

            if rpc_method == "initialize":
                res: Any = {
                    "protocolVersion": params.get("protocolVersion", "2025-06-18"),
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "apps", "version": "1.0"},
                }
                resp_obj = {"jsonrpc": "2.0", "id": msg["id"], "result": res}
            elif rpc_method == "ping":
                resp_obj = {"jsonrpc": "2.0", "id": msg["id"], "result": {}}
            elif rpc_method == "tools/list":
                resp_obj = {"jsonrpc": "2.0", "id": msg["id"], "result": {"tools": self.tools}}
            elif rpc_method == "tools/call":
                tool_name = str(params.get("name") or "")
                args = params.get("arguments") or {}
                self.calls.append((tool_name, args))
                fn = self.handlers.get(tool_name)
                if fn is None:
                    resp_obj = {
                        "jsonrpc": "2.0",
                        "id": msg["id"],
                        "result": {
                            "content": [{"type": "text", "text": f"unknown tool {tool_name}"}],
                            "isError": True,
                        },
                    }
                else:
                    text = fn(args)
                    resp_obj = {
                        "jsonrpc": "2.0",
                        "id": msg["id"],
                        "result": {
                            "content": [{"type": "text", "text": text}],
                            "isError": False,
                        },
                    }
            else:
                resp_obj = {
                    "jsonrpc": "2.0",
                    "id": msg["id"],
                    "error": {"code": -32601, "message": f"Unknown method {rpc_method}"},
                }

            payload = json.dumps(resp_obj).encode("utf-8")
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                b"Mcp-Session-Id: mock-mcp-1\r\n"
                + f"Content-Length: {len(payload)}\r\nConnection: close\r\n\r\n".encode("ascii")
                + payload
            )
            await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()


def _map_container_path(
    workdir: pathlib.Path,
    container_workdir: str,
    raw_path: str,
    *,
    container_tmp: pathlib.Path | None = None,
) -> pathlib.Path:
    """Maps container path (`/app/...`, `/tmp/...`, or relative) inside isolated dirs."""
    norm = posixpath.normpath(
        raw_path if raw_path.startswith("/") else posixpath.join(container_workdir, raw_path)
    )
    prefix = container_workdir.rstrip("/")
    if container_tmp is not None and (norm == "/tmp" or norm.startswith("/tmp/")):
        rel = "" if norm == "/tmp" else norm[len("/tmp/") :]
        base_dir = container_tmp
    elif norm == prefix:
        rel = ""
        base_dir = workdir
    elif norm.startswith(prefix + "/"):
        rel = norm[len(prefix) + 1 :]
        base_dir = workdir
    else:
        raise ValueError(f"Path {raw_path!r} escapes mock container workdir {container_workdir!r}")
    resolved = (base_dir / rel).resolve()
    root_resolved = base_dir.resolve()
    if resolved != root_resolved and root_resolved not in resolved.parents:
        raise ValueError(f"Path traversal blocked: {raw_path!r}")
    return resolved


def _rewrite_workdir_refs(
    command: str,
    workdir: pathlib.Path,
    container_workdir: str,
    *,
    container_tmp: pathlib.Path | None = None,
) -> str:
    """Rewrites `/app/...` and `/tmp/...` tokens in shell commands to host mock paths."""
    replacements: dict[str, str] = {
        container_workdir.rstrip("/"): workdir.resolve().as_posix(),
    }
    if container_tmp is not None:
        replacements["/tmp"] = container_tmp.resolve().as_posix()
    prefixes = sorted(replacements, key=len, reverse=True)
    alternation = "|".join(re.escape(p) for p in prefixes)
    pattern = re.compile(rf"(?<![A-Za-z0-9_])({alternation})(?=/|$|[\s'\"`])")
    return pattern.sub(lambda m: replacements[m.group(1)], command)


def _run_bash_sync(
    command: str,
    workdir: pathlib.Path,
    container_workdir: str,
    timeout_sec: int,
    *,
    container_tmp: pathlib.Path | None = None,
) -> dict[str, Any]:
    """Executes `command` via bash (or fallback sh) inside `workdir`."""
    bash_exe = shutil.which("bash")
    if not bash_exe:
        return {
            "ok": False,
            "error": "bash executable not found on host PATH",
        }
    rewritten = _rewrite_workdir_refs(
        command,
        workdir,
        container_workdir,
        container_tmp=container_tmp,
    )
    env = os.environ.copy()
    env["MSYS_NO_PATHCONV"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    py_dir = str(pathlib.Path(sys.executable).parent)
    env["PATH"] = py_dir + os.pathsep + env.get("PATH", "")
    try:
        proc = subprocess.run(
            [bash_exe, "-c", rewritten],
            cwd=str(workdir),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=max(1, min(timeout_sec, 60)),
        )
        out = proc.stdout.decode("utf-8", errors="replace")
        truncated = len(out.encode("utf-8")) > 100_000
        if truncated:
            out = out[:50_000] + "\n[truncated]\n" + out[-50_000:]
        return {
            "ok": True,
            "exit_code": int(proc.returncode),
            "output": out,
            "truncated": truncated,
            "timed_out": False,
        }
    except subprocess.TimeoutExpired as exc:
        raw_out = exc.stdout if isinstance(exc.stdout, bytes) else b""
        return {
            "ok": True,
            "exit_code": 124,
            "output": raw_out.decode("utf-8", errors="replace"),
            "truncated": False,
            "timed_out": True,
        }


def _http_forward_sync(
    method: str,
    url: str,
    headers: dict[str, str],
    body_b64: str | None,
    timeout_sec: int,
    allowed_bases: list[str],
) -> dict[str, Any]:
    """Forwards a `http` protocol request to an allowed local MCP server URL."""
    if not any(url == b or url.startswith(b.rstrip("/") + "/") for b in allowed_bases):
        return {"ok": False, "error": f"URL {url!r} is not an allowed MCP server"}
    body = base64.b64decode(body_b64) if body_b64 else None
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=max(1, min(timeout_sec, 60))) as resp:
            resp_bytes = resp.read()
            resp_headers = {k: v for k, v in resp.headers.items()}
            return {
                "ok": True,
                "status": int(resp.status),
                "headers": resp_headers,
                "body_b64": base64.b64encode(resp_bytes).decode("ascii"),
                "truncated": False,
            }
    except urllib.error.HTTPError as exc:
        resp_bytes = exc.read()
        return {
            "ok": True,
            "status": int(exc.code),
            "headers": {k: v for k, v in exc.headers.items()},
            "body_b64": base64.b64encode(resp_bytes).decode("ascii"),
            "truncated": False,
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


@dataclasses.dataclass
class MockEvalOutcome:
    """Captured WebSocket protocol session outcome from `MockEvaluator`."""

    ended_type: str
    final_message: str
    logs: list[str]
    usage_events: list[dict[str, Any]]
    workdir: pathlib.Path
    wall_time_sec: float


class MockEvaluator:
    """Offline PLE Protocol v1 evaluator talking to `harness/serve.py` over WebSocket."""

    def __init__(self, container_workdir: str = "/app") -> None:
        self.container_workdir = container_workdir

    async def run_session(
        self,
        ws_url: str,
        *,
        instruction: str,
        workdir: pathlib.Path,
        mcp_servers: list[dict[str, Any]] | None = None,
        timeout_sec: int = 300,
        cancel_after_sec: float | None = None,
    ) -> MockEvalOutcome:
        """Executes one PLE protocol v1 task session against `ws_url`."""
        mcp_servers = mcp_servers or []
        allowed_bases = [str(s["url"]) for s in mcp_servers]
        logs: list[str] = []
        usage_events: list[dict[str, Any]] = []
        ended_type = "closed"
        final_message = ""
        start = time.monotonic()

        with tempfile.TemporaryDirectory(prefix="ple_mock_tmp_") as tmp_dir:
            container_tmp = pathlib.Path(tmp_dir)
            return await self._run_session_ws(
                ws_url=ws_url,
                instruction=instruction,
                workdir=workdir,
                container_tmp=container_tmp,
                allowed_bases=allowed_bases,
                mcp_servers=mcp_servers,
                logs=logs,
                usage_events=usage_events,
                ended_type=ended_type,
                final_message=final_message,
                timeout_sec=timeout_sec,
                cancel_after_sec=cancel_after_sec,
                start=start,
            )

    async def _run_session_ws(
        self,
        *,
        ws_url: str,
        instruction: str,
        workdir: pathlib.Path,
        container_tmp: pathlib.Path,
        allowed_bases: list[str],
        mcp_servers: list[dict[str, Any]],
        logs: list[str],
        usage_events: list[dict[str, Any]],
        ended_type: str,
        final_message: str,
        timeout_sec: int,
        cancel_after_sec: float | None,
        start: float,
    ) -> MockEvalOutcome:
        async with websockets.connect(ws_url, max_size=16 * 2**20, ping_interval=None) as ws:
            task_frame = {
                "type": "task",
                "protocol": 1,
                "session": secrets.token_hex(8),
                "instruction": instruction,
                "workdir": self.container_workdir,
                "limits": {
                    "agent_timeout_sec": timeout_sec,
                    "exec_timeout_sec": 60,
                    "max_output_bytes": 100_000,
                    "max_write_bytes": 10_000_000,
                },
                "mcp_servers": mcp_servers,
            }
            await ws.send(json.dumps(task_frame))

            cancel_task: asyncio.Task[None] | None = None

            async def _send_cancel() -> None:
                assert cancel_after_sec is not None
                await asyncio.sleep(cancel_after_sec)
                with contextlib.suppress(Exception):
                    await ws.send(json.dumps({"type": "cancel", "reason": "timeout"}))

            if cancel_after_sec is not None:
                cancel_task = asyncio.create_task(_send_cancel())

            try:
                async for raw in ws:
                    msg = json.loads(raw)
                    mtype = msg.get("type")
                    if mtype == "log":
                        logs.append(str(msg.get("text") or ""))
                    elif mtype == "usage":
                        usage_events.append(msg)
                    elif mtype == "done":
                        ended_type = "done"
                        final_message = str(msg.get("final_message") or "")
                        break
                    elif mtype == "error":
                        ended_type = "error"
                        final_message = str(msg.get("message") or "")
                        break
                    elif mtype in ("exec", "read_file", "write_file", "http"):
                        reply = await self._handle_request(
                            msg,
                            workdir,
                            allowed_bases,
                            container_tmp=container_tmp,
                        )
                        await ws.send(json.dumps(reply))
            finally:
                if cancel_task is not None and not cancel_task.done():
                    cancel_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await cancel_task

        return MockEvalOutcome(
            ended_type=ended_type,
            final_message=final_message,
            logs=logs,
            usage_events=usage_events,
            workdir=workdir,
            wall_time_sec=round(time.monotonic() - start, 3),
        )

    async def _handle_request(
        self,
        msg: dict[str, Any],
        workdir: pathlib.Path,
        allowed_bases: list[str],
        *,
        container_tmp: pathlib.Path | None = None,
    ) -> dict[str, Any]:
        rid = str(msg["id"])
        mtype = msg["type"]
        try:
            if mtype == "read_file":
                target = _map_container_path(
                    workdir,
                    self.container_workdir,
                    str(msg["path"]),
                    container_tmp=container_tmp,
                )
                if not target.is_file():
                    return {"type": "result", "id": rid, "ok": False, "error": "file not found"}
                data = target.read_bytes()
                return {
                    "type": "result",
                    "id": rid,
                    "ok": True,
                    "content_b64": base64.b64encode(data).decode("ascii"),
                    "size": len(data),
                    "truncated": False,
                }
            if mtype == "write_file":
                target = _map_container_path(
                    workdir,
                    self.container_workdir,
                    str(msg["path"]),
                    container_tmp=container_tmp,
                )
                target.parent.mkdir(parents=True, exist_ok=True)
                data = base64.b64decode(str(msg["content_b64"]))
                mode = "ab" if msg.get("append") else "wb"
                with target.open(mode) as fh:
                    fh.write(data)
                return {
                    "type": "result",
                    "id": rid,
                    "ok": True,
                    "size": target.stat().st_size,
                }
            if mtype == "exec":
                res = await asyncio.to_thread(
                    _run_bash_sync,
                    str(msg["command"]),
                    workdir,
                    self.container_workdir,
                    int(msg.get("timeout_sec") or 60),
                    container_tmp=container_tmp,
                )
                return {"type": "result", "id": rid, **res}
            if mtype == "http":
                res = await asyncio.to_thread(
                    _http_forward_sync,
                    str(msg.get("method") or "GET"),
                    str(msg["url"]),
                    dict(msg.get("headers") or {}),
                    msg.get("body_b64"),
                    int(msg.get("timeout_sec") or 60),
                    allowed_bases,
                )
                return {"type": "result", "id": rid, **res}
        except Exception as exc:  # noqa: BLE001
            return {
                "type": "result",
                "id": rid,
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
            }
        return {"type": "result", "id": rid, "ok": False, "error": f"Unknown type {mtype}"}


def find_free_port() -> int:
    """Allocates a free localhost TCP port."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@contextlib.asynccontextmanager
async def start_harness_subprocess(
    repo_root: pathlib.Path,
    *,
    model_name: str,
    base_url: str,
    extra_env: dict[str, str] | None = None,
):
    """Spawns `harness/serve.py` on a free TCP port and terminates cleanly on exit."""
    port = find_free_port()
    env = os.environ.copy()
    env.update(
        {
            "PORT": str(port),
            "MODEL_NAME": model_name,
            "MODEL_BASE_URL": base_url,
            "MODEL_API_KEY": "mock-key",
            "OPENAI_BASE_URL": base_url,
            "OPENAI_API_KEY": "mock-key",
            "HARNESS_MODE": "baseline",
            "PYTHONUNBUFFERED": "1",
        }
    )
    if extra_env:
        env.update(extra_env)

    serve_script = repo_root / "harness" / "serve.py"
    proc = subprocess.Popen(
        [sys.executable, str(serve_script)],
        cwd=str(repo_root),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                stderr = proc.stderr.read() if proc.stderr else ""
                raise RuntimeError(f"serve.py exited early ({proc.returncode}): {stderr}")
            try:
                reader, writer = await asyncio.open_connection("127.0.0.1", port)
                writer.close()
                await writer.wait_closed()
                break
            except OSError:
                await asyncio.sleep(0.05)
        else:
            raise TimeoutError(f"serve.py failed to listen on port {port} within 15s")
        yield f"ws://127.0.0.1:{port}", port
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


@dataclasses.dataclass(frozen=True)
class MockTaskSpec:
    """Definition of one deterministic offline mock benchmark task."""

    task_id: str
    instruction: str
    initial_files: dict[str, str]
    mcp_mode: str  # "none" | "small" | "large"
    make_responder: Callable[[str], ResponderFn]
    grade: Callable[[MockEvalOutcome, str], tuple[float, bool | None]]


def _smoke_responder(_secret_word: str) -> ResponderFn:
    def _respond(_req: dict[str, Any], call_idx: int) -> MockResponseSpec:
        if call_idx == 0:
            return MockResponseSpec(
                tool_calls=[
                    {
                        "name": "write_file",
                        "arguments": json.dumps({"path": "hello.txt", "content": "HELLO\n"}),
                    }
                ],
                prompt_tokens=150,
                completion_tokens=30,
                cached_tokens=50,
            )
        return MockResponseSpec(
            text="Wrote /app/hello.txt with HELLO.",
            prompt_tokens=200,
            completion_tokens=20,
            cached_tokens=120,
        )

    return _respond


def _grade_smoke(outcome: MockEvalOutcome, _secret_word: str) -> tuple[float, bool | None]:
    hello = outcome.workdir / "hello.txt"
    ok = hello.is_file() and hello.read_text(encoding="utf-8") == "HELLO\n"
    return (1.0 if ok else 0.0, ok)


def _mcp_responder(_secret_word: str) -> ResponderFn:
    def _respond(req: dict[str, Any], call_idx: int) -> MockResponseSpec:
        if call_idx == 0:
            return MockResponseSpec(
                tool_calls=[{"name": "apps__secret_word", "arguments": "{}"}],
                prompt_tokens=180,
                completion_tokens=20,
            )
        if call_idx == 1:
            last_tool_msg = next(
                (m["content"] for m in reversed(req["messages"]) if m["role"] == "tool"),
                "",
            )
            word = last_tool_msg.splitlines()[0].strip()
            return MockResponseSpec(
                tool_calls=[
                    {
                        "name": "write_file",
                        "arguments": json.dumps({"path": "mcp.txt", "content": word}),
                    }
                ],
                prompt_tokens=220,
                completion_tokens=25,
                cached_tokens=140,
            )
        return MockResponseSpec(
            text="Retrieved secret from MCP and wrote /app/mcp.txt.",
            prompt_tokens=260,
            completion_tokens=20,
            cached_tokens=180,
        )

    return _respond


def _grade_mcp(outcome: MockEvalOutcome, secret_word: str) -> tuple[float, bool | None]:
    mcp_file = outcome.workdir / "mcp.txt"
    ok = mcp_file.is_file() and mcp_file.read_text(encoding="utf-8").strip() == secret_word
    return (1.0 if ok else 0.0, ok)


_SIZING_FILES: dict[str, str] = {
    "SPEC_RevA_SUPERSEDED.txt": (
        "STATUS: SUPERSEDED BY RevB\nmin_ampacity_A: 100\nmax_vdrop_pct: 5.0\n"
    ),
    "SPEC_RevB.txt": (
        "STATUS: ACTIVE GOVERNING SPEC\n"
        "min_ampacity_A: 120\n"
        "max_vdrop_pct: 3.0\n"
        "required_deliverable: /app/deliverable.json\n"
    ),
    "catalog.csv": (
        "cable_id,ampacity_A,vdrop_pct,cost_usd\n"
        "C1,130,4.1,800\n"
        "C2,150,2.4,1200\n"
        "C3,200,1.5,1600\n"
    ),
}


def _sizing_pass_responder(_secret_word: str) -> ResponderFn:
    py_script = (
        "import csv, json\n"
        "rows = list(csv.DictReader(open('/app/catalog.csv')))\n"
        "valid = [r for r in rows if float(r['ampacity_A']) >= 120 "
        "and float(r['vdrop_pct']) <= 3.0]\n"
        "best = min(valid, key=lambda r: float(r['cost_usd']))\n"
        "out = {'cable_id': best['cable_id'], 'ampacity_A': float(best['ampacity_A']), "
        "'vdrop_pct': float(best['vdrop_pct']), 'cost_usd': float(best['cost_usd'])}\n"
        "open('/app/deliverable.json', 'w').write(json.dumps(out))\n"
        "print(json.dumps(out))\n"
    )

    def _respond(_req: dict[str, Any], call_idx: int) -> MockResponseSpec:
        if call_idx == 0:
            args_json = json.dumps({"path": "SPEC_RevB.txt"})
            return MockResponseSpec(
                tool_calls=[{"name": "read_file", "arguments": args_json}],
                prompt_tokens=220,
                completion_tokens=25,
            )
        if call_idx == 1:
            cmd = f"python -c {shlex.quote(py_script)}"
            return MockResponseSpec(
                tool_calls=[
                    {
                        "name": "bash",
                        "arguments": json.dumps({"command": cmd}),
                    }
                ],
                prompt_tokens=300,
                completion_tokens=60,
                cached_tokens=180,
            )
        if call_idx == 2:
            return MockResponseSpec(
                tool_calls=[
                    {"name": "read_file", "arguments": json.dumps({"path": "deliverable.json"})}
                ],
                prompt_tokens=380,
                completion_tokens=25,
                cached_tokens=260,
            )
        return MockResponseSpec(
            text="Selected cable C2 ($1200, 150 A, 2.4% vdrop) in /app/deliverable.json.",
            prompt_tokens=420,
            completion_tokens=30,
            cached_tokens=300,
        )

    return _respond


def _sizing_gate_fail_responder(_secret_word: str) -> ResponderFn:
    def _respond(_req: dict[str, Any], call_idx: int) -> MockResponseSpec:
        if call_idx == 0:
            return MockResponseSpec(
                tool_calls=[
                    {
                        "name": "read_file",
                        "arguments": json.dumps({"path": "SPEC_RevA_SUPERSEDED.txt"}),
                    }
                ],
                prompt_tokens=220,
                completion_tokens=25,
            )
        if call_idx == 1:
            payload = {"cable_id": "C1", "ampacity_A": 130.0, "vdrop_pct": 4.1, "cost_usd": 800.0}
            return MockResponseSpec(
                tool_calls=[
                    {
                        "name": "write_file",
                        "arguments": json.dumps(
                            {"path": "deliverable.json", "content": json.dumps(payload)}
                        ),
                    }
                ],
                prompt_tokens=300,
                completion_tokens=40,
                cached_tokens=180,
            )
        return MockResponseSpec(
            text="Selected cable C1 ($800) based on RevA spec.",
            prompt_tokens=350,
            completion_tokens=25,
            cached_tokens=240,
        )

    return _respond


def _grade_sizing(outcome: MockEvalOutcome, _secret_word: str) -> tuple[float, bool | None]:
    deliv = outcome.workdir / "deliverable.json"
    if not deliv.is_file():
        return (0.0, False)
    data = json.loads(deliv.read_text(encoding="utf-8"))
    amp_ok = float(data.get("ampacity_A", 0.0)) >= 120.0
    vdrop_ok = float(data.get("vdrop_pct", 99.0)) <= 3.0
    cost = float(data.get("cost_usd", 999999.0))
    schema_ok = isinstance(data.get("cable_id"), str) and cost > 0.0
    checks = [schema_ok, amp_ok, vdrop_ok, True]
    p = sum(1 for c in checks if c) / len(checks)
    gate_ok = schema_ok and amp_ok and vdrop_ok
    g = 1.0 if gate_ok else 0.0
    c_bound = 1200.0
    o_naive = 1200.0 / 1600.0
    o_raw = min(1.0, c_bound / cost)
    o_prime = max(0.0, min(1.0, (o_raw - o_naive) / (1.0 - o_naive)))
    score = round(0.4 * p + 0.6 * g * o_prime, 6)
    return (score, gate_ok)


MOCK_TASKS: dict[str, MockTaskSpec] = {
    "mock-smoke-hello": MockTaskSpec(
        task_id="mock-smoke-hello",
        instruction="Write /app/hello.txt containing exactly HELLO\\n.",
        initial_files={},
        mcp_mode="none",
        make_responder=_smoke_responder,
        grade=_grade_smoke,
    ),
    "mock-mcp-secret": MockTaskSpec(
        task_id="mock-mcp-secret",
        instruction="Call MCP secret_word tool and write /app/mcp.txt with that single word.",
        initial_files={},
        mcp_mode="small",
        make_responder=_mcp_responder,
        grade=_grade_mcp,
    ),
    "mock-sizing-pass": MockTaskSpec(
        task_id="mock-sizing-pass",
        instruction="Size the cheapest cable from catalog.csv meeting active SPEC limits.",
        initial_files=_SIZING_FILES,
        mcp_mode="none",
        make_responder=_sizing_pass_responder,
        grade=_grade_sizing,
    ),
    "mock-sizing-gate-fail": MockTaskSpec(
        task_id="mock-sizing-gate-fail",
        instruction="Size the cheapest cable from catalog.csv meeting active SPEC limits.",
        initial_files=_SIZING_FILES,
        mcp_mode="none",
        make_responder=_sizing_gate_fail_responder,
        grade=_grade_sizing,
    ),
}


async def run_mock_round(
    repo_root: pathlib.Path,
    *,
    task_ids: list[str] | None = None,
    run_idx: int = 1,
    experiment_id: str = "mock-smoke",
    phase: str = "phase1-baseline",
    git_commit: str = "HEAD",
    pricing: dict[str, ModelPricing] | None = None,
    max_cost_usd: float | None = None,
    spent_so_far_usd: float = 0.0,
    on_record: Callable[[TrialRecord], Any] | None = None,
) -> tuple[list[TrialRecord], float, bool]:
    """Runs one repetition of mock tasks through `harness/serve.py`.

    Returns `(records, run_cost_usd, budget_exceeded)`. Stops early before the next
    task if `spent_so_far_usd + run_cost_usd` exceeds `max_cost_usd`.
    """
    selected = task_ids or list(MOCK_TASKS.keys())
    for tid in selected:
        if tid not in MOCK_TASKS:
            raise ValueError(f"Unknown mock task {tid!r}; available: {sorted(MOCK_TASKS)}")

    records: list[TrialRecord] = []
    run_cost_usd = 0.0
    if max_cost_usd is not None and spent_so_far_usd > max_cost_usd:
        return (records, 0.0, True)

    for tid in selected:
        spec = MOCK_TASKS[tid]
        secret_word = f"MOCK-{secrets.token_hex(4).upper()}"
        with tempfile.TemporaryDirectory(prefix=f"ple-mock-{tid}-") as tmp:
            workdir = pathlib.Path(tmp)
            for rel, content in spec.initial_files.items():
                target = workdir / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")

            async with MockOpenAIServer(spec.make_responder(secret_word)) as oai:
                mcp_cm: contextlib.AbstractAsyncContextManager[MockMCPServer | None]
                if spec.mcp_mode == "small":
                    tools = [
                        {
                            "name": "secret_word",
                            "description": "Returns the secret word.",
                            "inputSchema": {"type": "object", "properties": {}},
                        }
                    ]

                    def _secret_handler(
                        _args: dict[str, Any],
                        word: str = secret_word,
                    ) -> str:
                        return word

                    mcp_cm = MockMCPServer(tools, {"secret_word": _secret_handler})
                else:
                    mcp_cm = contextlib.nullcontext(None)

                async with mcp_cm as mcp:
                    mcp_servers = (
                        [
                            {
                                "name": "apps",
                                "url": mcp.url,
                                "transport": "streamable-http",
                            }
                        ]
                        if mcp is not None
                        else []
                    )
                    async with start_harness_subprocess(
                        repo_root,
                        model_name="mock-model",
                        base_url=oai.base_url,
                    ) as (ws_url, _port):
                        evaluator = MockEvaluator()
                        outcome = await evaluator.run_session(
                            ws_url,
                            instruction=spec.instruction,
                            workdir=workdir,
                            mcp_servers=mcp_servers,
                        )
            score, gate_pass = spec.grade(outcome, secret_word)
            transcript = "\n".join(outcome.logs)
            telemetry = parse_telemetry_from_transcript(transcript)
            in_tok = int(telemetry.get("input_tokens") or 0)
            cache_tok = int(telemetry.get("cache_read_tokens") or 0)
            out_tok = int(telemetry.get("output_tokens") or 0)
            if in_tok == 0 and outcome.usage_events:
                in_tok = sum(int(u.get("input_tokens") or 0) for u in outcome.usage_events)
                cache_tok = sum(
                    int(u.get("cache_read_tokens") or 0) for u in outcome.usage_events
                )
                out_tok = sum(int(u.get("output_tokens") or 0) for u in outcome.usage_events)
            cost_usd, estimated = estimate_cost_usd(
                "mock-model",
                in_tok,
                out_tok,
                cache_tok,
                pricing=pricing,
            )
            rec = TrialRecord(
                experiment_id=experiment_id,
                phase=phase,
                harness_mode="baseline",
                git_commit=git_commit,
                model_api="mock/mock-model",
                task_id=tid,
                split="mock",
                run_idx=run_idx,
                timestamp_utc=utc_now_iso(),
                score=score,
                reward=score,
                measured=True,
                status="ok" if outcome.ended_type == "done" else outcome.ended_type,
                gate_pass=gate_pass,
                input_tokens=in_tok,
                cache_read_tokens=cache_tok,
                output_tokens=out_tok,
                total_tokens=in_tok + out_tok,
                cost_usd=cost_usd,
                cost_is_estimated=estimated,
                wall_time_sec=outcome.wall_time_sec,
                tool_calls_total=(
                    None
                    if telemetry.get("tool_calls_total") is None
                    else int(telemetry["tool_calls_total"])
                ),
                tool_calls_by_name={
                    str(k): int(v)
                    for k, v in (telemetry.get("tool_calls_by_name") or {}).items()
                },
                turns=None if telemetry.get("turns") is None else int(telemetry["turns"]),
                compactions=(
                    None
                    if telemetry.get("compactions") is None
                    else int(telemetry["compactions"])
                ),
                retries=None if telemetry.get("retries") is None else int(telemetry["retries"]),
            )
            records.append(rec)
            run_cost_usd += float(cost_usd or 0.0)
            if on_record is not None:
                on_record(rec)
            if max_cost_usd is not None and (spent_so_far_usd + run_cost_usd) > max_cost_usd:
                return (records, round(run_cost_usd, 6), True)

    return (records, round(run_cost_usd, 6), False)


async def run_mock_suite(
    repo_root: pathlib.Path,
    *,
    task_ids: list[str] | None = None,
    runs: int = 3,
    experiment_id: str = "mock-smoke",
    phase: str = "phase1-baseline",
    git_commit: str = "HEAD",
    pricing: dict[str, ModelPricing] | None = None,
) -> list[TrialRecord]:
    """Runs offline mock tasks for `runs` repetitions through live `harness/serve.py`."""
    records: list[TrialRecord] = []
    for run_idx in range(1, runs + 1):
        round_records, _, _ = await run_mock_round(
            repo_root,
            task_ids=task_ids,
            run_idx=run_idx,
            experiment_id=experiment_id,
            phase=phase,
            git_commit=git_commit,
            pricing=pricing,
        )
        records.extend(round_records)
    return records
