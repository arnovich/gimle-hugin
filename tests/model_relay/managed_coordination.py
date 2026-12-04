"""Offline composition of native workflows with Taskvalet's managed controls.

This fixture backend owns local context managers and child handles. It does not
implement Linux isolation, process recovery or a production cleanup guardian.
Taskvalet remains the sole ledger, receipt store and job inventory.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import signal
import subprocess
import time
from contextlib import ExitStack, contextmanager
from typing import Any, Callable, Iterator
from uuid import uuid4

from taskvalet.swarm_host.broker import MemberBroker
from taskvalet.swarm_host.fixture_services import fixture_cancel
from taskvalet.swarm_host.inventory import Inventory
from taskvalet.swarm_host.linux import cleanup, control_lease
from taskvalet.swarm_member import AssignmentBinding
from taskvalet.swarm_run import RunLedger, RunRefused

from .check_cli_configuration import BINARY, PIN
from .coordination import CoordinationTrial
from .coordination_native import make_budget
from .metered_gateway import fixture_package_digest


class BrokerProvider:
    """Adapt the existing native bridges without exposing credentials or tokens."""

    def __init__(self, owner: ManagedCoordination, role: str) -> None:
        """Keep the host-side member name fixed outside model arguments."""
        self.owner, self.role = owner, role

    def definitions(self) -> list[dict]:
        """Require admission even for native tool discovery."""
        return self.owner.broker.dispatch(
            self.role,
            self.owner.budget.tokens[self.role],
            "definitions",
            "",
            {},
        )

    def invoke_result(self, name: str, arguments: dict) -> dict:
        """Use a host-issued request ID and the broker's durable native receipt."""
        return self.invoke_with_id(str(uuid4()), name, arguments)

    def invoke_with_id(self, identity: str, name: str, arguments: dict) -> dict:
        """Preserve one native runtime invocation through the broker receipt."""
        try:
            return self.owner.dispatch(
                self.role, identity, {"name": name, "arguments": arguments}
            )
        except RunRefused:
            return {"is_error": True, "content": {"error": "managed_refused"}}


class ManagedCoordination:
    """Use generic rehearsal admission without weakening the notebook profile."""

    def __init__(self, trial: CoordinationTrial) -> None:
        """Prepare one canonical lifetime without starting accounting or members."""
        self.trial = trial
        fresh = not (trial.root / "canonical-host").exists()
        self.budget = make_budget(trial, prepare_only=True)
        self.inventory = Inventory(self.budget.ledger)
        self.broker = MemberBroker(
            self.budget.ledger, self.budget.tokens, clock=self.budget.clock
        )
        self.canary = trial.root / "prepared-artifact"
        artifact = b"Offline admission artifact.\n"
        if fresh:
            with self.canary.open("xb") as stream:
                stream.write(artifact)
            self.canary.chmod(0o600)
        self._canary_sha = hashlib.sha256(artifact).hexdigest()
        self._handles: dict[str, ExitStack] = {}
        self._stopped: set[str] = set()
        self._stop_failed: set[str] = set()

    def __enter__(self) -> ManagedCoordination:
        """Return the inert prepared fixture."""
        return self

    def __exit__(self, *args: Any) -> None:
        """Fence and attempt all exact cleanup even on native failures."""
        self.cancel()

    @property
    def resources(self) -> list[dict]:
        """Read the canonical owned-resource inventory."""
        return self.inventory.resources("unit")

    def prepare(self) -> RunLedger:
        """Repeat preparation without replacing deadlines or identity."""
        return self.budget.host.prepare(self.budget.spec)

    def status(self) -> dict:
        """Inspect state without recovering, admitting or dispatching work."""
        return self.budget.host.status(self.budget.spec.run_id)

    def provider(self, role: str) -> BrokerProvider:
        """Return only a host-side adapter for the exact prepared member."""
        if role not in self.trial.roles:
            raise RunRefused("Unknown prepared member")
        return BrokerProvider(self, role)

    def _verify_preparation(self) -> None:
        """Use the same frozen-artifact and original-claim checks for both entrances."""
        try:
            valid = (
                fixture_package_digest() == self.budget.spec.package_sha256
                and hashlib.sha256(BINARY.read_bytes()).hexdigest() == PIN
                and hashlib.sha256(self.canary.read_bytes()).hexdigest()
                == self._canary_sha
            )
        except OSError as error:
            raise RunRefused("Prepared runtime artifact unavailable") from error
        if not valid:
            raise RunRefused("Prepared runtime artifacts changed")
        for role, binding in self.trial.bindings.items():
            current = self.trial.participants[role].call(
                "assignment", {"task": self.trial.tasks[role]}
            )
            try:
                valid = AssignmentBinding.from_task(current) == binding
            except ValueError:
                valid = False
            if not valid:
                raise RunRefused("Prepared assignment claim changed")

    def _attach_members(self) -> None:
        """Attach exactly the original five journals, closing partial attachment."""
        # Attach all original journals before admitting accounting. A partial
        # attachment failure leaves no active work authority.
        try:
            for role in self.trial.roles:
                self.broker.attach(
                    role,
                    self.trial.participants[role],
                    self.trial.fixture.binding,
                )
        except BaseException:
            for role in self.trial.roles:
                self.broker.close(role)
            raise
        for role in self.trial.roles:
            self.trial.members[role].provider = self.provider(role)

    def admit(self) -> None:
        """Validate frozen bytes and original claims before rehearsal admission."""
        if self.status()["state"] != "prepared":
            raise RunRefused("Prepared lifetime has already been used")
        self._verify_preparation()
        try:
            self._attach_members()
            self.budget.host.submit(self.budget.spec.run_id, rehearsal=True)
        except BaseException:
            for role in self.trial.roles:
                self.broker.close(role)
            raise

    def attach_shared(self, context: dict) -> None:
        """Attach after the shared runner's one-shot admission, without renewing it."""
        from taskvalet.mixed_runner import verify_driver_context

        origin = verify_driver_context(context)
        snapshot = self.status()
        if (
            origin.spec != self.budget.spec
            or origin.host_state_root != str(self.budget.host.root)
            or snapshot["state"] != "rehearsing"
            or snapshot["calls"]
            or any(
                snapshot[k] != v
                for k, v in origin.lifetime.model_dump().items()
            )
        ):
            raise RunRefused(
                "Shared native attachment differs from its original lifetime"
            )
        self._verify_preparation()
        self._attach_members()

    def dispatch(self, role: str, request_id: str, body: dict) -> dict:
        """Apply native claim, job and tool limits at the existing broker commit."""
        return self.broker.dispatch(
            role, self.budget.tokens[role], "invoke", request_id, body
        )

    def tool_message(self, envelope: dict) -> object:
        """Trace authenticated private tool traffic without replacing native receipts."""
        role = envelope["member"]
        token = self.budget.tokens.get(role)
        if not token or not hmac.compare_digest(token, envelope["token"]):
            raise RunRefused("Fixture broker capability refused")
        if envelope["action"] == "invoke":
            body = envelope["body"]
            if set(body) != {"name", "arguments"}:
                raise RunRefused("Fixture tool envelope refused")
            return self.trial.members[role].invoke_with_id(
                envelope["request_id"], body["name"], body["arguments"]
            )
        return self.broker.dispatch(**envelope)

    def _intent(self, label: str) -> str:
        """Persist ownership before an external resource can start."""
        self.budget.ledger.require_work(clock=self.budget.clock)
        identity = self.inventory.prefix + label.replace("_", "-") + ".service"
        if not self.inventory.unit(identity, {"fixture_resource": label}):
            raise RunRefused("An owned resource cannot be restarted")
        return identity

    @contextmanager
    def own(self, label: str, factory: Callable[[], Any]) -> Iterator[Any]:
        """Record intent before entering an actual local listener context."""
        with control_lease(self.budget.ledger):
            identity = self._intent(label)
            stack = ExitStack()
            # A failed __enter__ is deliberately unconfirmed, not successful stop.
            resource = stack.enter_context(factory())
            self._handles[identity] = stack
        try:
            yield resource
        finally:
            self.stop(identity, timeout=2)

    def launch(self, *args: Any, **kwargs: Any) -> subprocess.Popen:
        """Record a child intent before Popen and retain only its exact handle."""
        if kwargs.get("start_new_session") is not True:
            raise RunRefused("Fixture child requires a separate process group")
        with control_lease(self.budget.ledger):
            identity = self._intent("coding-child-" + str(len(self.resources)))
            process = subprocess.Popen(*args, **kwargs)
            stack = ExitStack()

            def stop_child() -> None:
                """Stop only this still-live process group; never adopt a PID."""
                if process.poll() is None:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.wait(timeout=1)
                # An exited leader does not prove its descendants have stopped.
                # Never kill an unpinned, possibly reused process-group ID.
                until = time.monotonic() + 1
                while True:
                    try:
                        os.killpg(process.pid, 0)
                    except ProcessLookupError:
                        break
                    if time.monotonic() >= until:
                        raise RunRefused("Fixture process group still exists")
                    time.sleep(0.01)

            stack.callback(stop_child)
            self._handles[identity] = stack
        return process

    def stop(self, identity: str, *, timeout: float) -> None:
        """Close only a retained fixture handle; unknown ownership is incomplete."""
        if identity in self._stopped:
            return
        if identity in self._stop_failed:
            raise RunRefused("Prior fixture teardown remains unconfirmed")
        if identity not in self._handles:
            raise RunRefused("No confirmed fixture handle for owned resource")
        before = time.monotonic()
        try:
            self._handles[identity].close()
            if time.monotonic() - before > timeout:
                raise TimeoutError("Fixture teardown exceeded cleanup bound")
        except BaseException:
            self._stop_failed.add(identity)
            raise
        self._stopped.add(identity)

    def cancel(self) -> dict:
        """Reuse runner fencing, inventory and exact synthetic-job cancellation."""

        def cancel_job(item: dict, timeout: float) -> None:
            """Keep the original actor, target and source checks in Taskvalet."""
            fixture_cancel(
                self.budget.ledger, self.trial.fixture.queue, item, timeout
            )

        result = cleanup(
            self.budget.ledger, self, cancel_job, clock=self.budget.clock
        )
        if result["complete"]:
            for role in self.trial.roles:
                self.broker.close(role)
        (self.trial.root / "managed-cleanup.json").write_text(
            json.dumps(result, indent=2) + "\n"
        )
        return result
