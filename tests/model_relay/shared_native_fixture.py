"""Exact-relay-port native Hugin child; no external model routes."""

import json
import os
import signal
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse


def run_hugin(workspace: Path, endpoint, token: str) -> dict:
    """Run the real native loop under a single-port network policy and deadline."""
    workspace.mkdir(mode=0o700)
    (workspace / "tmp").mkdir()
    executable = Path(sys.executable)
    real_executable = executable.resolve()
    port = urlparse(endpoint.base_url).port
    source_root = Path(__file__).resolve().parents[2]
    rules = (
        "(version 1) (allow default) (deny network*) "
        f'(allow network-outbound (remote ip "localhost:{port}")) '
        "(deny process-fork) (deny process-exec) "
        f"(allow process-exec (literal {json.dumps(str(real_executable))})) "
        "(deny file-write*) "
        f"(allow file-write* (subpath {json.dumps(str(workspace))}))"
    )
    args = [
        "/usr/bin/sandbox-exec",
        "-p",
        rules,
        str(executable),
        "-m",
        "tests.model_relay.hugin_budget_runner",
        "--base-url",
        endpoint.base_url,
        "--workspace",
        str(workspace),
    ]
    process = subprocess.Popen(
        args,
        cwd=workspace,
        env={
            "PATH": os.defpath,
            "TMPDIR": str(workspace / "tmp"),
            "PYTHONPATH": str(source_root),
            "PYTHONDONTWRITEBYTECODE": "1",
            "TASK004_FAKE_TOKEN": token,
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
    return {
        "exit": process.returncode,
        "stdout": stdout,
        "stderr": stderr,
        "policy": rules,
    }
