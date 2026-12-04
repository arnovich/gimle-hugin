"""Offline installed-worker exit checks; no synthetic checker completion is injected."""

from __future__ import annotations

import contextlib
import io
import json
import os
import socket
import subprocess
import sys
import threading
import time
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any

from .unix_relay import _HTTPServer


def verify_exit_evidence(
    *,
    job: dict,
    binding: dict,
    group: str,
    receipt: dict,
    group_empty: bool,
    descendant_stopped: bool,
    unrelated_alive: bool,
) -> None:
    """Require both exact attestation and independent kernel/process observations."""
    value = receipt.get("receipt", {})
    if (
        any(receipt.get(key) != binding[key] for key in ("worker_id", "lease"))
        or value.get("format") != "glitnir.worker-exit/v1"
        or value.get("method") != "linux-cgroup-v2"
        or value.get("job_id") != job["id"]
        or value.get("source_sha256") != job["request"]["source_sha256"]
        or value.get("cgroup") != group
        or value.get("empty") is not True
        or not all((group_empty, descendant_stopped, unrelated_alive))
    ):
        raise ValueError("Exact worker exit evidence is incomplete")


def wait_for(predicate, seconds: float = 5) -> Any:
    """Observe a bounded local test event without changing the original job clock."""
    cutoff = time.monotonic() + seconds
    while time.monotonic() < cutoff:
        result = predicate()
        if result:
            return result
        time.sleep(0.02)
    raise TimeoutError("Worker exit observation expired")


class LocalAPI:
    """Bridge only loopback HTTP to the real isolated authenticated Taskvalet API."""

    def __init__(self, fixture, stack: ExitStack) -> None:
        """Retain no ambient URL, credential or forwarding destination."""
        from fastapi.testclient import TestClient

        self.client = stack.enter_context(
            TestClient(fixture.app, base_url=fixture.origin)
        )
        self.heartbeat = lambda: None
        self.heartbeat_route = None
        self.drop_exit = False
        self.dropped = 0
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def setup(self):
                """Bound both idle I/O and absolute request lifetime before parsing."""
                super().setup()
                self.connection.settimeout(2)

                def expire():
                    try:
                        self.connection.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass

                self.expiry = threading.Timer(5, expire)
                self.expiry.daemon = True
                self.expiry.start()

            def finish(self):
                """Retire the deadline with its one owned connection."""
                try:
                    super().finish()
                finally:
                    self.expiry.cancel()

            def log_message(self, *_):
                """Keep capability headers and request bodies out of diagnostics."""

            def do_POST(self):
                """Forward bounded compute-only requests and optionally lose one reply."""
                size = int(self.headers.get("Content-Length", "0"))
                if (
                    not self.path.startswith(fixture.prefix + "/compute/")
                    or not 0 <= size <= 1_100_000
                ):
                    self.send_error(400)
                    return
                body = json.loads(self.rfile.read(size) or b"{}")
                response = owner.client.post(
                    self.path,
                    json=body,
                    headers={
                        "Authorization": self.headers.get("Authorization", "")
                    },
                )
                if response.is_success and self.path == owner.heartbeat_route:
                    owner.heartbeat()
                    # Observe any cancellation injected after the first native,
                    # authenticated lease check before replying to the worker.
                    response = owner.client.post(
                        self.path,
                        json=body,
                        headers={
                            "Authorization": self.headers.get(
                                "Authorization", ""
                            )
                        },
                    )
                if (
                    self.path.endswith("/stopped")
                    and response.is_success
                    and owner.drop_exit
                    and not owner.dropped
                ):
                    owner.dropped += 1
                    self.connection.shutdown(socket.SHUT_RDWR)
                    self.close_connection = True
                    return
                self.send_response(response.status_code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(response.content)))
                self.end_headers()
                self.wfile.write(response.content)

        class Server(_HTTPServer):
            def handle_error(self, request, client_address):
                """Record fixed error classes, never malformed client input."""
                owner.errors.append(type(sys.exc_info()[1]).__name__)

        self.errors = []
        self.server = Server(("127.0.0.1", 0), Handler)
        thread = threading.Thread(
            target=lambda: self.server.serve_forever(poll_interval=0.02),
            daemon=True,
        )
        thread.start()
        stack.callback(self.server.server_close)
        stack.callback(self.server.shutdown)
        self.url = f"http://127.0.0.1:{self.server.server_port}"


def escaped_descendant(group: Path, marker: Path) -> int:
    """Leave a real session-escaped, SIGTERM-resistant child after its leader exits."""
    code = """import os,signal,sys,time,json
from pathlib import Path
(Path(sys.argv[1])/'cgroup.procs').write_text(str(os.getpid()))
child=os.fork()
if child==0:
 os.setsid()
 signal.signal(signal.SIGTERM,signal.SIG_IGN)
 Path(sys.argv[2]).write_text(json.dumps({'pid':os.getpid(),'session':os.getsid(0)}))
 while True: time.sleep(1)
os._exit(0)
"""
    helper = subprocess.Popen(
        [sys.executable, "-I", "-B", "-c", code, str(group), str(marker)],
        start_new_session=True,
    )
    helper.wait(timeout=5)
    wait_for(marker.is_file)
    value = json.loads(marker.read_bytes())
    if value["session"] != value["pid"]:
        raise ValueError("Descendant did not escape the original session")
    return value["pid"]


def run(root: Path, delegated: Path, scenario: str) -> dict:
    """Run the actual worker and original lease API inside a delegated test service."""
    from glitnir.lean.project_inspection import TOOLCHAIN
    from glitnir_taskvalet.compute.__main__ import main as compute_main
    from glitnir_taskvalet.compute.client import Client, Settings, save_receipt
    from glitnir_taskvalet.compute.protocol import make_request
    from glitnir_taskvalet.compute.worker import Worker
    from taskvalet.compute import JobRequest
    from taskvalet.swarm_conformance import _Fixture
    from taskvalet.swarm_host.linux import process_identity

    if sys.platform != "linux" or os.geteuid() != 0 or root.exists():
        raise ValueError("Use a new private administrator Linux test root")
    if not root.is_absolute() or not root.parent.name.startswith(
        "task004-worker-exit-"
    ):
        raise ValueError("Use the exact isolated worker-exit namespace")
    if scenario not in {"normal", "cancel", "lost-exit"}:
        raise ValueError("Unknown isolated worker-exit scenario")
    root.mkdir(mode=0o700)
    prepared = root / "prepared"
    prepared.mkdir()
    (prepared / "lakefile.toml").write_text(
        'name = "exitfixture"\n[[lean_lib]]\nname = "Candidate"\n'
    )
    (prepared / "lake-manifest.json").write_text('{"packages": []}\n')
    (prepared / "lean-toolchain").write_text(TOOLCHAIN + "\n")
    (prepared / "Candidate.lean").write_text(
        "theorem exitCanary : True := by trivial\n"
    )
    request = make_request(
        prepared / "Candidate.lean", "exit-fixture", 60, 4096
    )
    with ExitStack() as stack:
        fixture = _Fixture(root, "workerexit", stack)
        api = LocalAPI(fixture, stack)
        credential = fixture.auth.issue(
            None, [fixture.project], role="compute_worker"
        )
        credential_file = root / "worker.json"
        save_receipt(
            credential_file,
            {**credential, "url": api.url, "projects": [fixture.project]},
        )
        client = Client(
            Settings(
                api.url,
                fixture.project,
                request["environment"],
                credential["token"],
            )
        )
        worker = Worker(
            client,
            prepared,
            root / "journal",
            containment_root=delegated,
            max_seconds=60,
            max_memory_mb=4096,
        )
        worker.register()
        job = fixture.queue.submit(
            fixture.project,
            "fixture-client",
            JobRequest.model_validate(request),
        )
        unrelated = subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", "import time;time.sleep(120)"],
            start_new_session=True,
        )
        observed = {}

        def heartbeat() -> None:
            """Inject real containment work at the worker's first authenticated heartbeat."""
            if observed:
                return
            directory = next((root / "journal").glob("*/lease.json")).parent
            intent = json.loads((directory / "exit-intent.json").read_bytes())
            group = Path(intent["cgroup"])
            pid = escaped_descendant(group, root / "descendant.json")
            observed.update(
                directory=directory,
                group=group,
                pid=pid,
                alive=process_identity(pid),
            )
            if not observed["alive"]:
                raise ValueError("Native descendant was not running")
            if scenario == "cancel":
                fixture.queue.cancel(
                    fixture.project, "fixture-client", job["id"]
                )

        api.heartbeat_route = (
            fixture.prefix + f"/compute/jobs/{job["id"]}/heartbeat"
        )
        api.heartbeat = heartbeat
        api.drop_exit = scenario == "lost-exit"
        try:
            try:
                worker.run_once(threading.Event())
            except OSError:
                if not api.dropped:
                    raise
            if not observed:
                raise ValueError(
                    "Worker did not enter the real contained job path"
                )
            directory, group = observed["directory"], observed["group"]
            receipt = json.loads((directory / "worker-exit.json").read_bytes())
            binding = json.loads((directory / "lease.json").read_bytes())
            group_empty = (
                "populated 0"
                in (group / "cgroup.events").read_text().splitlines()
            )
            verify_exit_evidence(
                job=job,
                binding=binding,
                group=str(group),
                receipt=receipt,
                group_empty=group_empty,
                descendant_stopped=process_identity(observed["pid"]) is None,
                unrelated_alive=unrelated.poll() is None,
            )
            before = fixture.queue.get(
                fixture.project, "fixture-client", job["id"]
            )
            if not before.get("worker_exit"):
                raise ValueError(
                    "Original API did not accept the actual exit receipt"
                )
            flags = [
                "--server",
                api.url,
                "--project",
                fixture.project,
                "--environment",
                request["environment"],
                "--credential-file",
                str(credential_file),
            ]
            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                retry = compute_main([*flags, "retry-exit", str(directory)])
            after = fixture.queue.get(
                fixture.project, "fixture-client", job["id"]
            )
            if retry != 0 or before != after:
                raise ValueError("Sealed exit replay changed the original job")
            missing = root / "missing-receipt"
            missing.mkdir()
            for name in ("lease.json", "exit-intent.json"):
                (missing / name).write_bytes((directory / name).read_bytes())
                (missing / name).chmod(0o600)
            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                refused = compute_main([*flags, "recover-exit", str(missing)])
            if refused == 0 or (missing / "worker-exit.json").exists():
                raise ValueError(
                    "Same-boot missing-receipt recovery was not refused"
                )
            if scenario == "cancel" and after["state"] != "cancelled":
                raise ValueError("Cancellation was promoted to completion")
            report = {
                "scenario": scenario,
                "real_worker": True,
                "real_cgroup_empty": group_empty,
                "escaped_descendant_stopped": True,
                "unrelated_process_survived": True,
                "authenticated_exit_accepted": True,
                "sealed_replay_preserved_job": True,
                "same_boot_missing_receipt_refused": True,
                "dropped_exit_replies": api.dropped,
                "job_state": after["state"],
                "checker_status": (after.get("result") or {}).get("status"),
                "proof_success_claimed": False,
                "actual_model_spend_micro_usd": 0,
                "launch_allowed": False,
                "production_qualified": False,
            }
            save_receipt(root / "result.json", report)
            return report
        finally:
            if unrelated.poll() is None:
                unrelated.kill()
            unrelated.wait(timeout=5)


if __name__ == "__main__":
    root = Path(sys.argv[1])
    group = Path("/sys/fs/cgroup") / Path(
        "/proc/self/cgroup"
    ).read_text().strip().split("::", 1)[1].lstrip("/")
    print(json.dumps(run(root, group, sys.argv[2])))
