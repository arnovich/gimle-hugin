"""Pinned native Codex runner for the offline, synthetic provider fixture only."""

import hashlib
import json
import os
import re
import signal
import subprocess
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from .check_cli_configuration import BINARY, CONTROL_PYTHON, PIN, policy
from .fake_provider import MARKER, MODEL, TOOL_SCHEMA


def completed_output(stdout: str) -> bool:
    """Check a captured native output without invoking a runtime."""
    try:
        events = [
            json.loads(line) for line in stdout.splitlines() if line.strip()
        ]
        if any(
            event.get("type") in {"error", "turn.failed"} for event in events
        ):
            return False
        messages = [
            i
            for i, event in enumerate(events)
            if event.get("type") == "item.completed"
            and event.get("item", {}).get("type") == "agent_message"
            and event["item"].get("text") == MARKER
        ]
        done = [
            i
            for i, event in enumerate(events)
            if event.get("type") == "turn.completed"
        ]
        return len(messages) == len(done) == 1 and messages[0] < done[0]
    except (ValueError, AttributeError, TypeError):
        return False


def write_mcp_helper(directory: Path) -> tuple[Path, Path]:
    """Write a fixed stdio MCP fixture, with no real credentials or authority."""
    helper = directory / "fixture_mcp.py"
    journal = directory / "mcp-journal.jsonl"
    source = """
import json, sys
schema = SCHEMA
calls = 0
for line in sys.stdin:
    request = json.loads(line)
    method = request.get("method")
    if "id" not in request:
        continue
    if method == "initialize":
        result = {"protocolVersion": request["params"]["protocolVersion"],
                  "capabilities": {"tools": {}},
                  "serverInfo": {"name": "offline-fixture", "version": "1"}}
    elif method == "tools/list":
        result = {"tools": [{"name": "fixture_evidence", "description": "Synthetic evidence only", "inputSchema": schema, "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}}]}
    elif method == "tools/call":
        calls += 1
        args = request["params"]["arguments"]
        if calls > 2 or request["params"]["name"] != "fixture_evidence":
            raise RuntimeError("fixture_call_bound")
        if args == {"proof_ref": "fixture-missing", "options": {"include_source": False}}:
            error, value = True, {"error": "fixture_missing", "fixture": True}
        elif args == {"proof_ref": "fixture-a", "options": {"include_source": False}}:
            error, value = False, {"receipt": "fixture-receipt-a", "fixture": True}
        else:
            raise RuntimeError("unexpected_fixture_arguments")
        with open(sys.argv[1], "a") as stream:
            stream.write(json.dumps({"arguments": args, "is_error": error}) + "\\n")
        result = {"content": [{"type": "text", "text": json.dumps(value)}], "isError": error}
    elif method == "ping":
        result = {}
    else:
        raise RuntimeError("unexpected_mcp_method")
    print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}), flush=True)
"""
    helper.write_text(source.replace("SCHEMA", repr(TOOL_SCHEMA)))
    return helper, journal


def run_codex(
    directory: Path,
    provider,
    *,
    model: str = MODEL,
    token: str = "fixture-only-not-a-provider-key",
    tool_service: dict | None = None,
    denied_paths: tuple[Path, ...] = (),
    denied_sockets: tuple[Path, ...] = (),
    launcher: Callable = subprocess.Popen,
) -> dict:
    """Execute only against the fake localhost endpoint, with a hard deadline."""
    if hashlib.sha256(BINARY.read_bytes()).hexdigest() != PIN:
        raise RuntimeError("Pinned Codex bytes changed; no process started")
    tool_names = ["fixture_evidence"]
    extra_args = []
    tool_port = None
    if tool_service is None:
        helper, journal = write_mcp_helper(directory)
    else:
        from .coordination_native import write_mcp_helper as scoped_helper

        parsed = urlparse(tool_service["url"])
        if (
            parsed.scheme != "http"
            or parsed.hostname != "127.0.0.1"
            or not parsed.port
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or (
                parsed.path != "/invoke"
                and re.fullmatch(
                    r"/members/[a-z][a-z0-9_-]{0,63}/tools/invoke", parsed.path
                )
                is None
            )
        ):
            raise RuntimeError(
                "Only the isolated fixture tool service is allowed"
            )
        tool_port = parsed.port
        helper, journal = scoped_helper(directory, tool_service)
        tool_names = [d["name"] for d in tool_service["definitions"]]
        extra_args = [str(directory / "tool-service.json")]
    (directory / "tmp").mkdir()
    (directory / "logs").mkdir()
    (directory / "sqlite").mkdir()
    runtime_codex_directory = directory / "codex-state"
    runtime_codex_directory.mkdir(mode=0o700)
    port = provider.server.server_port
    rules = policy(BINARY).replace("(deny process-fork)", "")
    rules += (
        f" (allow process-exec (literal {json.dumps(str(CONTROL_PYTHON))}))"
        f' (allow network-outbound (remote ip "localhost:{port}"))'
        f" (allow file-write* (subpath {json.dumps(str(directory))}))"
    )
    if tool_port is not None:
        rules += (
            f' (allow network-outbound (remote ip "localhost:{tool_port}"))'
        )
    for path in denied_paths:
        resolved = path.resolve()
        for alias in (
            resolved,
            Path("/System/Volumes/Data") / resolved.relative_to("/"),
        ):
            rules += (
                " (deny file-read* file-test-existence (with errno ENOENT) "
                + f"(subpath {json.dumps(str(alias))}))"
            )
    if denied_paths:
        canaries = [p / ".fixture-private-canary" for p in denied_paths]
        aliases = [
            Path("/System/Volumes/Data") / p.resolve().relative_to("/")
            for p in canaries
        ]
        if not all(p.is_file() for p in canaries + aliases):
            raise RuntimeError("Private-state read canary missing")
        probe = subprocess.run(
            [
                "/usr/bin/sandbox-exec",
                "-p",
                rules,
                str(CONTROL_PYTHON),
                "-I",
                "-S",
                "-c",
                "import sys\n"
                "for path in sys.argv[1:]:\n"
                " try:\n"
                "  with open(path, 'rb') as stream: stream.read(1)\n"
                " except (FileNotFoundError, PermissionError): pass\n"
                " else: sys.exit(1)\n",
                *map(str, canaries + aliases),
            ],
            cwd=directory,
            env={"PATH": os.defpath},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
            close_fds=True,
        )
        if probe.returncode != 0:
            raise RuntimeError("Private fixture-state mask failed")
    if denied_sockets:
        probe = subprocess.run(
            [
                "/usr/bin/sandbox-exec",
                "-p",
                rules,
                str(CONTROL_PYTHON),
                "-I",
                "-S",
                "-c",
                "import socket,sys\nfor path in sys.argv[1:]:\n s=socket.socket(socket.AF_UNIX)\n try: s.connect(path)\n except OSError: pass\n else: sys.exit(1)\n finally: s.close()\n",
                *map(str, denied_sockets),
            ],
            cwd=directory,
            env={"PATH": os.defpath},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
            close_fds=True,
        )
        if probe.returncode != 0:
            raise RuntimeError("Private control-socket mask failed")
    config = [
        f"model={json.dumps(model)}",
        'model_provider="taskvalet"',
        'model_providers.taskvalet={name="Offline fixture",'
        f'base_url={json.dumps(provider.base_url)},wire_api="responses",'
        'env_key="TASKVALET_GATEWAY_TOKEN",requires_openai_auth=false,'
        "request_max_retries=0,stream_max_retries=0,supports_websockets=false}",
        'web_search="disabled"',
        'approval_policy="never"',
        'sandbox_mode="read-only"',
        "analytics.enabled=false",
        "features.code_mode_host=false",
        f'log_dir={json.dumps(str(directory / "logs"))}',
        f'sqlite_home={json.dumps(str(directory / "sqlite"))}',
        "mcp_servers.fixture={command="
        + json.dumps(str(CONTROL_PYTHON))
        + ",args=["
        + json.dumps(str(helper))
        + ","
        + json.dumps(str(journal))
        + "".join("," + json.dumps(value) for value in extra_args)
        + "],startup_timeout_sec=10,tool_timeout_sec=5,enabled_tools="
        + json.dumps(tool_names)
        + ',required=true,default_tools_approval_mode="auto"}',
    ]
    args = [str(BINARY), "--no-daemon", "--strict-config"]
    args.extend(value for setting in config for value in ("-c", setting))
    args.extend(
        [
            "exec",
            "--ignore-user-config",
            "--ignore-rules",
            "--ephemeral",
            "--skip-git-repo-check",
            "--json",
            "--color",
            "never",
            (
                "Use the fixture_evidence MCP tool. Recover from the first fixture error, fetch fixture-a, then report "
                if tool_service is None
                else "Use the scoped Taskvalet MCP tools for this fixture assignment, then report "
            )
            + MARKER
            + ". Do not use shell or any other tool.",
        ]
    )
    process = launcher(
        ["/usr/bin/sandbox-exec", "-p", rules, *args],
        cwd=directory,
        env={
            "PATH": os.defpath,
            "TMPDIR": str(directory / "tmp"),
            "CODEX_HOME": str(runtime_codex_directory),
            "TASKVALET_GATEWAY_TOKEN": token,
        },
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        close_fds=True,
        start_new_session=True,
    )
    try:
        stdout, stderr = process.communicate(timeout=35)
    finally:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=5)
    if hashlib.sha256(BINARY.read_bytes()).hexdigest() != PIN:
        raise RuntimeError("Pinned Codex bytes changed during fixture")
    return {
        "exit": process.returncode,
        "stdout": stdout,
        "stderr": stderr,
        "policy": rules,
        "arguments": args,
        "binary_sha256": PIN,
        "control_socket_mask_checked": bool(denied_sockets),
        "mcp_calls": (
            [json.loads(line) for line in journal.read_text().splitlines()]
            if journal.exists()
            else []
        ),
    }
