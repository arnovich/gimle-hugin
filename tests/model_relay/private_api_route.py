"""Bounded private Unix-to-TLS byte route and its independent owning supervisor.

The forwarder has one fixed loopback target and never terminates TLS. Only the
supervisor signals its retained child handles. Missing receipts stay unknown.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import signal
import socket
import stat
import subprocess
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

from taskvalet.swarm_run import RunLedger, RunRefused

from .shared_linux_attachment import _exclusive_json, _private_bytes

RESERVE = 4.0


def read_json(path: Path) -> dict:
    """Read bounded private control metadata without following a replacement link."""
    if not is_published(path):
        raise RunRefused("Private control metadata is not published")
    return json.loads(_private_bytes(path, 16384))


def is_published(path: Path) -> bool:
    """Require a private completion marker before consuming immutable metadata."""
    marker = path.with_name(path.name + ".ready")
    try:
        info = marker.lstat()
    except FileNotFoundError:
        return False
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_nlink != 1
        or info.st_mode & 0o077
        or info.st_size != 0
    ):
        raise RunRefused("Private control publication marker refused")
    return True


def publish_json(path: Path, value: dict) -> None:
    """Announce an exclusive immutable document only after its payload is durable."""
    _exclusive_json(path, value)
    directory = os.open(
        path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    )
    try:
        os.fsync(directory)
        marker = path.with_name(path.name + ".ready")
        descriptor = os.open(
            marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600
        )
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
        os.fsync(directory)
    finally:
        os.close(directory)


def digest(path: Path) -> str:
    """Hash exact bounded private control metadata."""
    return hashlib.sha256(_private_bytes(path, 16384)).hexdigest()


def validate_owner(root: Path, reference: dict) -> dict:
    """Validate the immutable original process/socket inventory, never signal its PIDs."""
    directory = root / "api-route"
    if set(reference) != {"path", "sha256"} or reference["path"] != str(
        directory / "owner.json"
    ):
        raise RunRefused("Original API route owner reference differs")
    if digest(Path(reference["path"])) != reference["sha256"]:
        raise RunRefused("Original API route owner pin differs")
    data = read_json(Path(reference["path"]))
    if (
        data["format"] != "task004.api-route-owner/v1"
        or data["root"] != str(root)
        or data["socket"] != str(directory / "api.sock")
        or set(data["processes"]) != {"api", "forwarder", "supervisor"}
        or len(set(data["processes"].values())) != 3
        or any(
            type(pid) is not int or pid <= 0
            for pid in data["processes"].values()
        )
    ):
        raise RunRefused("Original API route inventory differs")
    return data


def validate_route(root: Path, route: dict, origin: str) -> dict:
    """Pin the private socket inode, fixed API origin and one original run scope."""
    if not isinstance(route, dict) or set(route) != {
        "socket",
        "owner",
        "scope",
    }:
        raise RunRefused("Private control route descriptor differs")
    owner = validate_owner(root, route["owner"])
    if route["socket"] != owner["socket"] or owner["origin"] != origin:
        raise RunRefused("Private control route target differs")
    if (
        route["scope"]["path"] != str(root / "api-route/scope.json")
        or digest(Path(route["scope"]["path"])) != route["scope"]["sha256"]
    ):
        raise RunRefused("Original API route scope pin differs")
    scope = read_json(Path(route["scope"]["path"]))
    if (
        scope["format"] != "task004.api-route-scope/v1"
        or scope["owner_sha256"] != route["owner"]["sha256"]
    ):
        raise RunRefused("Original API route scope differs")
    if (
        owner["ceiling_monotonic"] > scope["cleanup_monotonic_deadline"]
        or owner["ceiling_wall"] > scope["cleanup_wall_deadline"]
    ):
        raise RunRefused("API route exceeds original cleanup lifetime")
    info = Path(route["socket"]).lstat()
    if (
        not stat.S_ISSOCK(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
        or (info.st_dev, info.st_ino)
        != (owner["socket_dev"], owner["socket_inode"])
    ):
        raise RunRefused("Original private control socket changed")
    check_heartbeat(
        root,
        route["owner"]["sha256"],
        route["scope"]["sha256"],
        deadline=owner["ceiling_monotonic"] - RESERVE,
    )
    if (root / "api-route/result.json").exists():
        raise RunRefused("Original API route lifetime has already stopped")
    return scope


def owned_command(module: str, config: dict, *arguments: str) -> list[str]:
    """Arm absolute lifetime and parent loss before importing application modules."""
    from .tls_fixture import isolated_command

    command = isolated_command(module, *arguments)
    guard = (
        "import os,signal,time,threading\n"
        + f"_owner={os.getpid()!r};_mono={config['ceiling_monotonic']!r};_wall={config['ceiling_wall']!r}\n"
        + "if os.getppid()!=_owner: os._exit(72)\n"
        + "_left=min(_mono-time.monotonic(),_wall-time.time())\n"
        + "if _left<=0: os._exit(73)\n"
        + "signal.setitimer(signal.ITIMER_REAL,_left)\n"
        + "def _guard_parent():\n"
        + " while True:\n"
        + "  if os.getppid()!=_owner: os._exit(72)\n"
        + "  time.sleep(0.02)\n"
        + "threading.Thread(target=_guard_parent,daemon=True).start()\n"
    )
    command[4] = guard + command[4]
    return command


def read_heartbeat(path: Path, *, deadline: float | None = None) -> dict:
    """Reopen superseded atomic publications within one bounded current-path read."""
    cutoff = (
        min(time.monotonic() + 0.1, deadline)
        if deadline is not None
        else time.monotonic() + 0.1
    )

    def trusted(info: os.stat_result) -> bool:
        return (
            stat.S_ISREG(info.st_mode)
            and info.st_uid == os.getuid()
            and info.st_nlink == 1
            and not info.st_mode & 0o077
            and 0 < info.st_size <= 16384
        )

    def metadata(info: os.stat_result) -> tuple:
        return (
            info.st_dev,
            info.st_ino,
            info.st_uid,
            info.st_mode,
            info.st_size,
            info.st_mtime_ns,
            info.st_ctime_ns,
        )

    for _ in range(3):
        if time.monotonic() >= cutoff:
            break
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            before = os.fstat(stream.fileno())
            if before.st_nlink == 0:
                continue
            if not trusted(before):
                raise RunRefused("Untrusted private heartbeat file")
            raw = stream.read(16385)
            after = os.fstat(stream.fileno())
            if after.st_nlink == 0:
                continue
            if (
                not trusted(after)
                or metadata(before) != metadata(after)
                or len(raw) != before.st_size
            ):
                raise RunRefused("Private heartbeat changed in place")
            current = path.lstat()
            if not trusted(current):
                raise RunRefused("Untrusted current heartbeat file")
            if (current.st_dev, current.st_ino) != (after.st_dev, after.st_ino):
                continue
            if metadata(current) != metadata(after):
                raise RunRefused("Current heartbeat changed in place")
            if time.monotonic() >= cutoff:
                break
            return json.loads(raw)
    raise RunRefused("Heartbeat kept changing during its bounded fresh read")


def check_heartbeat(
    root: Path, owner_sha: str, scope_sha: str, *, deadline: float | None = None
) -> None:
    """Treat stale supervision as a stop signal, never as transferable authority."""
    value = read_heartbeat(root / "api-route/heartbeat.json", deadline=deadline)
    if (
        value.get("owner_sha256") != owner_sha
        or value.get("scope_sha256") != scope_sha
        or not 0 <= time.monotonic() - value["monotonic"] <= 1
        or not -0.1 <= time.time() - value["wall"] <= 1
    ):
        raise RunRefused("Original control API supervision is unavailable")


class ControlRouteOwner:
    """Retain the supervisor handle and one immutable inventory; never restart it."""

    def __init__(
        self,
        root: Path,
        project: str,
        origin: str,
        listener: socket.socket,
        *,
        seconds: int = 120,
    ) -> None:
        """Start one disposable supervisor with a pre-reserved original API socket."""
        from .tls_fixture import fixture_environment, isolated_command

        if not 6 <= seconds <= 360:
            raise RunRefused(
                "Control route lifetime must include its stop reserve"
            )
        self.root, self.directory = root, root / "api-route"
        self.directory.mkdir(mode=0o700)
        if len(os.fsencode(self.directory / "api.sock")) > 100:
            raise RunRefused(
                "Use a shorter private fixture root for the Unix socket"
            )
        at_mono, at_wall = time.monotonic(), time.time()
        config = {
            "root": str(root),
            "project": project,
            "origin": origin,
            "nonce": str(uuid4()),
            "ceiling_monotonic": at_mono + seconds,
            "ceiling_wall": at_wall + seconds,
        }
        path = self.directory / "config.json"
        publish_json(path, config)
        self._scope = None
        self._work_sha = None
        self._inventory = None
        self._log = (self.directory / "supervisor.log").open("w")
        self._log_path = self.directory / "supervisor.log"
        self._log_path.chmod(0o600)
        self.process = subprocess.Popen(
            isolated_command(
                "tests.model_relay.private_api_route",
                "supervise",
                str(path),
                str(listener.fileno()),
            ),
            env=fixture_environment(root),
            cwd=Path(__file__).parents[2],
            pass_fds=(listener.fileno(),),
            stdin=subprocess.DEVNULL,
            stdout=self._log,
            stderr=self._log,
            start_new_session=True,
        )
        self.reference = {
            "path": str(self.directory / "owner.json"),
            "sha256": "",
        }
        try:
            cutoff = time.monotonic() + min(10, seconds - RESERVE)
            while not is_published(Path(self.reference["path"])):
                if (
                    self.process.poll() is not None
                    or time.monotonic() >= cutoff
                ):
                    raise RunRefused(
                        "Control API supervisor failed bounded startup"
                    )
                time.sleep(0.02)
            self.reference["sha256"] = digest(Path(self.reference["path"]))
            self._inventory = validate_owner(root, self.reference)
        except BaseException:
            self.close()
            raise

    def inventory(self) -> dict:
        """Return sanitized administrative process ownership separate from native slots."""
        return {
            "roles": sorted(self._inventory["processes"]),
            "processes": dict(self._inventory["processes"]),
            "owner_sha256": self.reference["sha256"],
        }

    def bind(self, budget: Any) -> dict:
        """Bind once while prepared; reject a changed run or any extended lifetime."""
        snapshot = budget.ledger.snapshot()
        if snapshot["state"] != "prepared" or snapshot["calls"]:
            raise RunRefused(
                "Bind API route only to original unused preparation"
            )
        value = {
            "format": "task004.api-route-scope/v1",
            "owner_sha256": self.reference["sha256"],
            "run_id": budget.spec.run_id,
            "spec_sha256": budget.spec.digest,
            **{
                k: v
                for k, v in snapshot.items()
                if k == "boot" or k.endswith("_deadline")
            },
        }
        for key in ("monotonic", "wall"):
            if (
                self._inventory["ceiling_" + key]
                > value["cleanup_" + key + "_deadline"]
            ):
                raise RunRefused(
                    "API route cannot extend original cleanup cutoff"
                )
        path = self.directory / "scope.json"
        if path.exists():
            if read_json(path) != value:
                raise RunRefused(
                    "API route is already bound to another original scope"
                )
        else:
            publish_json(path, value)
        self._scope = {"path": str(path), "sha256": digest(path)}
        cutoff = min(
            time.monotonic() + 2, self._inventory["ceiling_monotonic"] - RESERVE
        )
        while True:
            if self.process.poll() is not None or time.monotonic() >= cutoff:
                raise RunRefused(
                    "Original supervisor did not acknowledge scope"
                )
            try:
                check_heartbeat(
                    self.root,
                    self.reference["sha256"],
                    self._scope["sha256"],
                    deadline=cutoff,
                )
                break
            except (OSError, KeyError, RunRefused):
                time.sleep(0.02)
        return {
            "socket": self._inventory["socket"],
            "owner": self.reference,
            "scope": self._scope,
        }

    def fail_child(self, role: str) -> None:
        """Inject failure only into one original disposable child through its owner."""
        if role not in {"api", "forwarder"}:
            raise RunRefused(
                "Only owned fixture children support failure injection"
            )
        publish_json(
            self.directory / "fault.json",
            {
                "nonce": read_json(self.directory / "config.json")["nonce"],
                "role": role,
            },
        )

    def stop(self, *, completed: bool = False) -> dict:
        """Stop only through the original supervisor; loss never manufactures a receipt."""
        stop = self.directory / "stop.json"
        if not stop.exists() and self.process.poll() is None:
            publish_json(
                stop,
                {
                    "nonce": read_json(self.directory / "config.json")["nonce"],
                    "owner_sha256": self.reference["sha256"],
                    "scope_sha256": (
                        self._scope["sha256"] if self._scope else None
                    ),
                    "reason": "completed" if completed else "aborted",
                    "work_receipt_sha256": (
                        self._work_sha if completed else None
                    ),
                },
            )
        try:
            self.process.wait(timeout=RESERVE + 1)
        except subprocess.TimeoutExpired:
            return {"complete": False, "error": "SupervisorStopUnconfirmed"}
        path = self.directory / "result.json"
        if not path.exists():
            return {"complete": False, "error": "IndependentReceiptMissing"}
        value = read_json(path)
        if self._inventory is None:
            return {"complete": False, "error": "OriginalInventoryUnavailable"}
        if (
            value.get("owner_sha256") != self.reference["sha256"]
            or value.get("processes") != self._inventory["processes"]
        ):
            raise RunRefused(
                "Administrative cleanup receipt differs from original ownership"
            )
        if (
            value.get("format") != "task004.api-route-cleanup/v1"
            or self.process.returncode != 0
            or set(value.get("child_returncodes", {})) != {"api", "forwarder"}
            or any(
                type(v) is not int for v in value["child_returncodes"].values()
            )
            or Path(self._inventory["socket"]).exists()
            or value.get("stopped_monotonic", float("inf"))
            > self._inventory["ceiling_monotonic"]
            or value.get("stopped_wall", float("inf"))
            > self._inventory["ceiling_wall"]
        ):
            return {"complete": False, "error": "AdministrativeExitUnconfirmed"}
        return value

    def finish(self, context: dict, result: dict) -> dict:
        """Require exact original job cleanup before stopping the administrative API."""
        from taskvalet.mixed_runner import verify_driver_context
        from taskvalet.mixed_systemd import MixedDriverResult
        from taskvalet.swarm_host.recovery import sealed_resources

        origin = verify_driver_context(context)
        report = MixedDriverResult.model_validate(result)
        if not report.cleanup.complete or report.cleanup.errors:
            raise RunRefused(
                "Confirm original guardian cleanup before administrative stop"
            )
        if self._scope is None:
            raise RunRefused("Control API route has no original run scope")
        if digest(Path(self._scope["path"])) != self._scope["sha256"]:
            raise RunRefused("Original administrative scope pin changed")
        validate_owner(self.root, self.reference)
        scope = read_json(Path(self._scope["path"]))
        try:
            records, invalid = sealed_resources(
                Path(origin.host_state_root) / origin.spec.run_id, origin.spec
            )
        except (OSError, ValueError, RuntimeError) as error:
            raise RunRefused(
                "Original work inventory is unavailable"
            ) from error
        raw = _private_bytes(
            Path(context["directory"]) / "driver-result.json", 1024**2
        )
        if MixedDriverResult.model_validate_json(raw) != report:
            raise RunRefused(
                "Original work receipt differs from supplied result"
            )
        self._work_sha = hashlib.sha256(raw).hexdigest()
        jobs = {r["id"] for r in records if r["kind"] == "job"}
        if (
            scope["spec_sha256"] != origin.spec.digest
            or scope["run_id"] != origin.spec.run_id
            or Path(origin.host_state_root).parent != self.root
            or any(
                scope[k] != v for k, v in origin.lifetime.model_dump().items()
            )
            or report.context_sha256 != context["sha256"]
            or str(report.execution_id) != context["execution_id"]
            or not report.cleanup.complete
            or invalid
            or {str(job) for job in report.cleanup.jobs} != jobs
            or len(report.cleanup.jobs) != len(jobs)
        ):
            raise RunRefused(
                "Confirm original guardian cleanup before administrative stop"
            )
        receipt = self.stop(completed=True)
        complete = (
            bool(receipt.get("complete"))
            and receipt.get("reason") == "completed"
            and receipt.get("scope_sha256") == self._scope["sha256"]
            and receipt.get("work_receipt_sha256") == self._work_sha
        )
        return {
            "format": "task004.control-completion/v1",
            "context_sha256": context["sha256"],
            "complete": complete and report.state == "complete",
            "native_cleanup_complete": report.cleanup.complete,
            "administrative_cleanup": receipt,
            "host_qualified": False,
        }

    def close(self) -> None:
        """Attempt bounded stop and close only the retained supervisor log handle."""
        try:
            result = self.stop()
            if not result.get("complete") and self.process.poll() is None:
                self.process.terminate()
                try:
                    self.process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    self.process.kill()
                    self.process.wait(timeout=1)
        finally:
            self._log.close()


def watch_parent(expected: int) -> None:
    """Exit this disposable child if its original supervisor disappears."""
    if expected <= 1 or os.getppid() != expected:
        raise RunRefused("Original supervisor is unavailable")

    def monitor() -> None:
        while True:
            if os.getppid() != expected:
                os._exit(72)
            time.sleep(0.02)

    threading.Thread(target=monitor, daemon=True).start()


async def forward(config: dict) -> None:
    """Forward opaque bytes only to one fixed loopback endpoint within hard bounds."""
    root = Path(config["root"])
    url = urlsplit(config["origin"])
    if (
        url.scheme != "https"
        or url.hostname != "127.0.0.1"
        or not url.port
        or config["origin"] != f"https://127.0.0.1:{url.port}"
    ):
        raise RunRefused("Only the pinned loopback API target is supported")
    path = root / "api-route/api.sock"
    active, connections, total = 0, 0, 0

    async def accept(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        nonlocal active, connections
        connections += 1
        if active >= 32 or connections > 1500:
            writer.close()
            await writer.wait_closed()
            return
        active += 1
        upstream = None
        try:
            other, upstream = await asyncio.wait_for(
                asyncio.open_connection("127.0.0.1", url.port), 1
            )

            async def pump(
                source: asyncio.StreamReader, target: asyncio.StreamWriter
            ) -> None:
                nonlocal total
                while chunk := await source.read(65536):
                    total += len(chunk)
                    if total > 64 * 1024**2:
                        raise RunRefused("Private route byte budget exceeded")
                    target.write(chunk)
                    await target.drain()

            tasks = [
                asyncio.create_task(pump(reader, upstream)),
                asyncio.create_task(pump(other, writer)),
            ]
            try:
                done, pending = await asyncio.wait(
                    tasks,
                    timeout=min(
                        60, config["ceiling_monotonic"] - time.monotonic()
                    ),
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for task in done:
                    task.result()
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        except (OSError, TimeoutError, RunRefused):
            pass
        finally:
            active -= 1
            for stream in (upstream, writer):
                if stream is not None:
                    stream.close()
                    try:
                        await asyncio.wait_for(stream.wait_closed(), 0.2)
                    except (OSError, TimeoutError):
                        pass

    server = await asyncio.start_unix_server(accept, str(path), limit=65536)
    path.chmod(0o600)
    info = path.lstat()
    publish_json(
        root / "api-route/socket-ready.json",
        {
            "pid": os.getpid(),
            "socket_inode": info.st_ino,
            "socket_dev": info.st_dev,
        },
    )
    async with server:
        await server.serve_forever()


def supervise(config: dict, descriptor: int) -> None:
    """Own original API/forwarder child handles through completion or bounded failure."""
    from .tls_fixture import fixture_environment

    root, directory = Path(config["root"]), Path(config["root"]) / "api-route"
    processes = {}
    inventory = None
    reason = "startup_failed"
    owner_sha = None
    scope_sha = None
    work_sha = None
    try:
        left = min(
            config["ceiling_monotonic"] - time.monotonic(),
            config["ceiling_wall"] - time.time(),
        )
        if left <= RESERVE:
            raise RunRefused("Original API preparation cutoff expired")
        seconds = max(1, math.floor(left - 0.25))
        processes["api"] = subprocess.Popen(
            owned_command(
                "tests.model_relay.tls_api",
                config,
                "--root",
                str(root),
                "--project",
                config["project"],
                "--fd",
                str(descriptor),
                "--seconds",
                str(seconds),
                "--owner-pid",
                str(os.getpid()),
                "--deadline-monotonic",
                str(config["ceiling_monotonic"]),
                "--deadline-wall",
                str(config["ceiling_wall"]),
            ),
            pass_fds=(descriptor,),
            env=fixture_environment(root),
            stdin=subprocess.DEVNULL,
        )
        os.close(descriptor)
        processes["forwarder"] = subprocess.Popen(
            owned_command(
                "tests.model_relay.private_api_route",
                config,
                "forward",
                str(directory / "config.json"),
                "--owner-pid",
                str(os.getpid()),
            ),
            env=fixture_environment(root),
            stdin=subprocess.DEVNULL,
        )
        cutoff = min(
            config["ceiling_monotonic"] - RESERVE, time.monotonic() + 8
        )
        while not is_published(directory / "socket-ready.json"):
            if (
                any(p.poll() is not None for p in processes.values())
                or time.monotonic() >= cutoff
            ):
                raise RunRefused("Original API route did not become ready")
            time.sleep(0.02)
        ready = read_json(directory / "socket-ready.json")
        inventory = {
            "format": "task004.api-route-owner/v1",
            "root": str(root),
            "origin": config["origin"],
            "socket": str(directory / "api.sock"),
            **{k: v for k, v in ready.items() if k != "pid"},
            "processes": {
                **{k: p.pid for k, p in processes.items()},
                "supervisor": os.getpid(),
            },
            "ceiling_monotonic": config["ceiling_monotonic"],
            "ceiling_wall": config["ceiling_wall"],
        }
        publish_json(directory / "owner.json", inventory)
        owner_sha = digest(directory / "owner.json")
        previous = (time.monotonic(), time.time())
        fault_seen = False
        while True:
            now = (time.monotonic(), time.time())
            if now[0] < previous[0] or now[1] < previous[1]:
                reason = "clock_discontinuity"
                break
            previous = now
            if any(p.poll() is not None for p in processes.values()):
                reason = "owned_child_lost"
                break
            if (
                min(
                    config["ceiling_monotonic"] - now[0],
                    config["ceiling_wall"] - now[1],
                )
                <= RESERVE
            ):
                reason = "deadline"
                break
            fault = directory / "fault.json"
            if not fault_seen and is_published(fault):
                value = read_json(fault)
                if (
                    value["nonce"] != config["nonce"]
                    or value["role"] not in processes
                ):
                    raise RunRefused("Owned fixture failure scope differs")
                processes[value["role"]].terminate()
                fault_seen = True
            scope = directory / "scope.json"
            if is_published(scope):
                current = digest(scope)
                value = read_json(scope)
                if (
                    (scope_sha and current != scope_sha)
                    or value["owner_sha256"] != owner_sha
                    or any(
                        config["ceiling_" + k]
                        > value["cleanup_" + k + "_deadline"]
                        for k in ("monotonic", "wall")
                    )
                ):
                    raise RunRefused("Original API route scope changed")
                scope_sha = current
            from taskvalet.swarm_host.notebook_profile import save_private

            save_private(
                directory / "heartbeat.json",
                {
                    "owner_sha256": owner_sha,
                    "scope_sha256": scope_sha,
                    "monotonic": now[0],
                    "wall": now[1],
                },
            )
            stop = directory / "stop.json"
            if is_published(stop):
                value = read_json(stop)
                if (
                    value["nonce"] != config["nonce"]
                    or value["owner_sha256"] != owner_sha
                    or value["scope_sha256"] != scope_sha
                ):
                    raise RunRefused("Original API stop ownership changed")
                reason = value["reason"]
                if reason not in {"completed", "aborted"}:
                    raise RunRefused("Unsupported administrative stop reason")
                work_sha = value["work_receipt_sha256"]
                break
            time.sleep(0.02)
    except (OSError, ValueError, KeyError, RunRefused):
        reason = "ownership_unavailable"
    finally:
        for process in processes.values():
            if process.poll() is None:
                process.terminate()
        cutoff = time.monotonic() + 2
        for process in processes.values():
            try:
                process.wait(timeout=max(0.01, cutoff - time.monotonic()))
            except subprocess.TimeoutExpired:
                process.kill()
        for process in processes.values():
            process.wait(timeout=1)
        path = directory / "api.sock"
        removed = False
        if inventory is not None and path.exists():
            info = path.lstat()
            if stat.S_ISSOCK(info.st_mode) and (info.st_dev, info.st_ino) == (
                inventory["socket_dev"],
                inventory["socket_inode"],
            ):
                path.unlink()
                removed = True
        if inventory is not None:
            publish_json(
                directory / "result.json",
                {
                    "format": "task004.api-route-cleanup/v1",
                    "owner_sha256": owner_sha,
                    "scope_sha256": scope_sha,
                    "processes": inventory["processes"],
                    "reason": reason,
                    "work_receipt_sha256": work_sha,
                    "child_returncodes": {
                        k: p.returncode for k, p in processes.items()
                    },
                    "socket_removed": removed,
                    "stopped_monotonic": time.monotonic(),
                    "stopped_wall": time.time(),
                    "complete": removed
                    and all(p.poll() is not None for p in processes.values()),
                },
            )


def main() -> None:
    """Run only the fixed private route or its independent supervisor."""
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["forward", "supervise"])
    parser.add_argument("config", type=Path)
    parser.add_argument("fd", nargs="?", type=int)
    parser.add_argument("--owner-pid", type=int)
    args = parser.parse_args()
    config = read_json(args.config)
    root = Path(config["root"])
    RunLedger._check_private(root, directory=True)
    if args.config != root / "api-route/config.json" or root != root.resolve():
        raise RunRefused("Private API route root differs")
    left = min(
        config["ceiling_monotonic"] - time.monotonic(),
        config["ceiling_wall"] - time.time(),
    )
    if not 0 < left <= 360:
        raise RunRefused(
            "Private API route requires its original bounded lifetime"
        )
    signal.setitimer(signal.ITIMER_REAL, left)
    if args.action == "forward":
        watch_parent(args.owner_pid)
        asyncio.run(forward(config))
    else:
        supervise(config, args.fd)


if __name__ == "__main__":
    main()
