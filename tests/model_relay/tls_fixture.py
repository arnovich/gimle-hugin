"""Synthetic fixture with actual private-CA TLS and an independent bounded API process."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import time
from contextlib import ExitStack
from dataclasses import asdict
from pathlib import Path
from typing import Any

import httpx
from taskvalet.compute import TERMINAL, WorkerRegistration
from taskvalet.pool_store import PoolStore
from taskvalet.swarm_conformance import _Fixture
from taskvalet.swarm_run import RunLedger, RunRefused


def fixture_environment(root: Path) -> dict[str, str]:
    """Allow only private fixture configuration into synthetic subprocesses."""
    return {
        "HOME": str(root),
        "XDG_CONFIG_HOME": str(root / "config"),
        "XDG_CACHE_HOME": str(root / "cache"),
        "TMPDIR": str(root),
        "PATH": "/usr/bin:/bin:/usr/sbin:/sbin",
        "LANG": "C",
        "OPENSSL_CONF": os.devnull,
    }


def isolated_command(module: str, *arguments: str) -> list[str]:
    """Ignore ambient Python startup inputs and use only explicit source paths."""
    source = (
        Path(sys.modules[_Fixture.__module__].__file__).resolve().parents[1]
    )
    paths = [str(Path(__file__).parents[2]), str(source)]
    bootstrap = (
        "import json,runpy,sys;sys.path[:0]=json.loads(sys.argv.pop(1));"
        "runpy.run_module(sys.argv.pop(1),run_name='__main__')"
    )
    return [
        sys.executable,
        "-I",
        "-B",
        "-c",
        bootstrap,
        json.dumps(paths),
        module,
        *arguments,
    ]


class TLSFixture(_Fixture):
    """Keep the existing fixture authority while moving all clients onto real TLS."""

    def __init__(self, root: Path, instance: str, stack: ExitStack) -> None:
        """Create fresh private state and retain the original independent process."""
        RunLedger._check_private(root, directory=True)
        if any(
            (root / (name + ".sqlite3")).exists()
            for name in ("access", "tasks", "compute", "pools")
        ):
            raise ValueError("Use a fresh unused synthetic fixture directory")
        self._process: subprocess.Popen | None = None
        self._clients_by_actor: dict[str, httpx.Client] = {}
        self.credentials_by_actor: dict[str, dict] = {}
        self._root = root
        self._certificates(root)
        self.ca_sha256 = hashlib.sha256(self.ca_file.read_bytes()).hexdigest()
        (root / "faults").mkdir(mode=0o700)
        (root / "wire.jsonl").touch(mode=0o600)
        try:
            super().__init__(root, instance, stack)
        except BaseException:
            stack.close()
            raise

    @staticmethod
    def _certificates(root: Path) -> None:
        """Create a private test CA and loopback leaf, with no system trust changes."""
        openssl = shutil.which("openssl")
        if openssl is None:
            raise RuntimeError(
                "The TLS fixture requires the existing OpenSSL command"
            )
        certs = root / "tls"
        certs.mkdir(mode=0o700)
        extensions = certs / "leaf.ext"
        extensions.write_text(
            "subjectAltName=IP:127.0.0.1,DNS:localhost\nbasicConstraints=critical,CA:FALSE\n"
            "keyUsage=critical,digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n"
        )
        commands = [
            [
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-days",
                "1",
                "-subj",
                "/CN=Synthetic private CA",
                "-addext",
                "basicConstraints=critical,CA:TRUE",
                "-addext",
                "keyUsage=critical,keyCertSign,cRLSign",
                "-addext",
                "subjectKeyIdentifier=hash",
                "-keyout",
                "ca.key",
                "-out",
                "ca.pem",
            ],
            [
                "req",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-subj",
                "/CN=localhost",
                "-keyout",
                "server.key",
                "-out",
                "server.csr",
            ],
            [
                "x509",
                "-req",
                "-in",
                "server.csr",
                "-CA",
                "ca.pem",
                "-CAkey",
                "ca.key",
                "-CAcreateserial",
                "-days",
                "1",
                "-extfile",
                "leaf.ext",
                "-out",
                "server.pem",
            ],
        ]
        for command in commands:
            subprocess.run(
                [openssl, *command],
                cwd=certs,
                env=fixture_environment(root),
                check=True,
                capture_output=True,
                timeout=10,
            )
        for path in certs.iterdir():
            path.chmod(0o600)

    @property
    def ca_file(self) -> Path:
        """Return this fixture's private test CA path."""
        return self._root / "tls/ca.pem"

    def _tls_context(self) -> ssl.SSLContext:
        """Use the original test CA bytes, never a changed trust file or ambient CA."""
        RunLedger._check_private(self.ca_file, directory=False)
        with self.ca_file.open("rb") as stream:
            data = stream.read(1024 * 1024 + 1)
        if (
            len(data) > 1024 * 1024
            or hashlib.sha256(data).hexdigest() != self.ca_sha256
        ):
            raise ValueError("Synthetic API CA pin changed")
        return ssl.create_default_context(cadata=data.decode("ascii"))

    @property
    def server_pid(self) -> int:
        """Return the owned API process identity without finding other processes."""
        assert self._process is not None
        return self._process.pid

    def _start_server(self) -> None:
        """Reserve the exact socket before spawning; never restart a consumed API lifetime."""
        if self._process is not None:
            return
        self.service.pools = PoolStore(self.root / "pools.sqlite3")
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(32)
        self.origin = f"https://127.0.0.1:{listener.getsockname()[1]}"
        log = self.stack.enter_context((self.root / "api.log").open("w"))
        environment = fixture_environment(self.root)
        try:
            self._process = subprocess.Popen(
                isolated_command(
                    "tests.model_relay.tls_api",
                    "--root",
                    str(self.root),
                    "--project",
                    self.project,
                    "--fd",
                    str(listener.fileno()),
                ),
                pass_fds=(listener.fileno(),),
                cwd=Path(__file__).parents[2],
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                start_new_session=True,
            )
            self.stack.callback(self._stop_server)
        finally:
            listener.close()
        cutoff = time.monotonic() + 10
        last_error = None
        with httpx.Client(
            base_url=self.origin,
            verify=self._tls_context(),
            trust_env=False,
            timeout=0.5,
        ) as client:
            while time.monotonic() < cutoff:
                if self._process.poll() is not None:
                    raise RuntimeError(
                        "Synthetic TLS API exited during startup"
                    )
                try:
                    if client.get("/api/v1/board").status_code == 401:
                        return
                except httpx.TransportError as error:
                    last_error = error
                    time.sleep(0.02)
        raise TimeoutError(
            "Synthetic TLS API failed its bounded startup"
        ) from last_error

    def _stop_server(self) -> None:
        """Stop only the retained child handle within one bounded cleanup interval."""
        if self._process is not None and self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait(timeout=2)

    def _client_options(self) -> dict[str, Any]:
        """Use ordinary verified TLS unless a reviewed fixture supplies a Unix route."""
        return {"verify": self._tls_context()}

    def client(self, credential: dict) -> httpx.Client:
        """Use exact origin and CA bytes without proxies, redirects or retry transports."""
        self._start_server()
        origin = httpx.URL(self.origin)

        def exact_origin(request: httpx.Request) -> None:
            if (request.url.scheme, request.url.host, request.url.port) != (
                origin.scheme,
                origin.host,
                origin.port,
            ):
                raise ValueError("Synthetic API origin differs")

        client = self.stack.enter_context(
            httpx.Client(
                base_url=self.origin,
                headers={"Authorization": "Bearer " + credential["token"]},
                **self._client_options(),
                trust_env=False,
                follow_redirects=False,
                timeout=10,
                event_hooks={"request": [exact_origin]},
            )
        )
        self._clients_by_actor[credential["actor"]] = client
        self.credentials_by_actor[credential["actor"]] = {
            **credential,
            "url": self.origin,
        }
        return client

    def _register_synthetic_worker(self) -> None:
        """Worker authority is synthetic and registration crosses the actual API socket."""
        key = self.auth.issue(None, [self.project], role="compute_worker")
        self.worker_client = self.client(key)
        registration = WorkerRegistration(
            worker_id=self.worker,
            environment=self.binding.environment,
            checker_sha256=self.binding.checker_sha256,
            max_seconds=60,
            max_memory_mb=4096,
        )
        response = self.worker_client.post(
            self.prefix + "/compute/workers",
            json=registration.model_dump(mode="json"),
        )
        response.raise_for_status()

    def finish_synthetic_job(
        self, job: dict, source: str, declaration: str
    ) -> None:
        """Use worker claim/report APIs for deterministic checker data, without Lean execution."""
        response = self.worker_client.post(
            self.prefix + f"/compute/workers/{self.worker}/claim",
            json={"expected_job": job["id"]},
        )
        response.raise_for_status()
        lease = response.json()
        if lease is None or lease["job"]["id"] != job["id"]:
            raise RuntimeError("Unexpected synthetic worker job")
        result = {
            "status": "checked_snapshot",
            "source_sha256": hashlib.sha256(source.encode()).hexdigest(),
            "toolchain": "leanprover/lean4:v4.35.0",
            "module": "Candidate",
            "withheld": None,
            "theorems": [
                {"name": declaration, "status": "checked", "axioms": []}
            ],
            "synthetic_fixture": True,
        }
        response = self.worker_client.post(
            self.prefix + f"/compute/jobs/{job['id']}/complete",
            json={
                "worker_id": self.worker,
                "lease": lease["lease"],
                "result": result,
            },
        )
        response.raise_for_status()
        self.synthetic_jobs += 1

    def cancel_synthetic_job(
        self, ledger: Any, item: dict, timeout: float
    ) -> None:
        """Use the original actor's network capability and exact inventoried job."""
        member = next(
            m
            for m in ledger.specification().members
            if m.name == item["member"]
        )
        cancel_network_job(
            self._clients_by_actor[member.binding.actor],
            self.prefix,
            ledger,
            item,
            timeout,
        )

    def drop_next(self, path: str, method: str = "POST") -> None:
        """Arm one test-only post-commit lost reply; no HTTP control route exposes this."""
        label = hashlib.sha256((method + path).encode()).hexdigest()
        marker = self.root / "faults" / label
        marker.touch(mode=0o600, exist_ok=False)

    def events(self) -> list[dict]:
        """Read bounded synthetic method/path observations, never headers or payloads."""
        return [
            json.loads(line)
            for line in (self.root / "wire.jsonl").read_text().splitlines()
        ]


def cancel_network_job(
    client: httpx.Client, prefix: str, ledger: Any, item: dict, timeout: float
) -> None:
    """Cancel only a confirmed exact job; missing or unreachable evidence stays unknown."""
    member = next(
        m for m in ledger.specification().members if m.name == item["member"]
    )
    if item["detail"]["binding"] != asdict(member.binding):
        raise RunRefused("Cleanup binding changed")
    cutoff = time.monotonic() + timeout

    def request(method: str) -> dict:
        remaining = cutoff - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Original network cleanup bound expired")
        response = client.request(
            method,
            prefix
            + "/compute/jobs/"
            + item["id"]
            + ("/cancel" if method == "POST" else ""),
            json={} if method == "POST" else None,
            timeout=remaining,
        )
        response.raise_for_status()
        value = response.json()
        if time.monotonic() >= cutoff:
            raise TimeoutError("Original network cleanup bound expired")
        return value

    job = request("GET")
    if (
        member.compute_binding is None
        or any(
            job["request"][k] != v
            for k, v in member.compute_binding.model_dump(
                mode="json", exclude={"expected_claim"}
            ).items()
        )
        or job["request"]["source_sha256"] != item["detail"]["source_sha256"]
    ):
        raise RunRefused("Cleanup target or source changed")
    if request("POST")["state"] not in TERMINAL:
        raise RunRefused("Original network job remains unconfirmed")
