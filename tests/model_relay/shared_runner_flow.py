"""Portable shared-runner conformance with real native clients and fake providers.

Only installed-root/kernel boundaries are simulated. The actual shared API,
runner, dispatch receipt, canonical ledger, native tool guards, model transports,
selection and cleanup run together. This is not Linux/remote qualification.
"""

from __future__ import annotations

import hashlib
import json
import signal
import sys
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import httpx
from taskvalet import pool_runner
from taskvalet.mixed_runner import (
    MixedHostExecution,
    open_driver_run,
    verify_driver_context,
)
from taskvalet.mixed_systemd import DriverCleanup, MixedDriverResult
from taskvalet.pool_models import MixedPoolProfile
from taskvalet.pool_profiles import MixedProfileMapping, RunnerConfig
from taskvalet.pool_store import PoolStore
from taskvalet.swarm_host.inventory import digest
from taskvalet.swarm_host.mixed_ssh_profile import MixedSSHProfile
from taskvalet.swarm_host.notebook_profile import save_private

from .coordination_native import run_native_trial


def run_bound_native_trial(
    context: dict, managed: Any, workspace: Path
) -> dict:
    """Use the exact original actors, claims and ledger in the reference driver."""
    origin = verify_driver_context(context)
    if (
        origin.spec != managed.budget.spec
        or origin.host_state_root != str(managed.budget.host.root)
        or any(
            asdict(member.binding)
            != asdict(managed.trial.bindings[member.name])
            for member in origin.spec.members
        )
    ):
        raise ValueError(
            "Native driver cannot replace its original assignment run"
        )
    open_driver_run(context, clock=managed.budget.clock)
    report = run_native_trial(
        managed.trial, workspace, management=managed, shared_context=context
    )
    snapshot = managed.budget.ledger.snapshot()
    summary = {
        "selected_only": report["selected_only"],
        "owner_queue_unchanged": report["owner_queue_unchanged"],
        "native_members": sorted(report["native_runs"]),
        "synthetic_exposure_micro_usd": snapshot["exposure_micro_usd"],
        "unsettled_calls": snapshot["unsettled_calls"],
        "actual_model_spend_micro_usd": 0,
        "actual_lean_verified": False,
        "linux_qualified": False,
    }
    directory = Path(context["directory"])
    artifact = directory / "summary.json"
    save_private(artifact, summary)
    cleanup = report["managed_cleanup"]
    result = MixedDriverResult(
        format="taskvalet.mixed-driver-result/v1",
        context_sha256=context["sha256"],
        execution_id=context["execution_id"],
        state="complete",
        cleanup=DriverCleanup(
            complete=cleanup["complete"], jobs=cleanup["jobs"], errors=[]
        ),
        artifacts=[
            {
                "name": artifact.name,
                "sha256": hashlib.sha256(artifact.read_bytes()).hexdigest(),
                "size": artifact.stat().st_size,
            }
        ],
    )
    save_private(
        directory / "driver-result.json", result.model_dump(mode="json")
    )
    return report


def run_shared_native_flow(
    managed: Any, workspace: Path, monkeypatch: Any
) -> dict:
    """Exercise the unmodified shared runner loop through an authenticated local API."""
    workspace.mkdir(mode=0o700)
    f = managed.trial.fixture
    f.service.pools = PoolStore(workspace / "pools.sqlite3")
    credential = f.auth.issue(None, [f.project], role="compute_runner")
    runner_client = f.client(credential)
    runner_id = str(uuid4())
    binding = {
        "host_id": "1" * 64,
        "runner_id": runner_id,
        "config_sha256": "2" * 64,
    }
    source_pin = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    mapping = MixedProfileMapping(
        name="mixed-native",
        services=workspace / "portable-services",
        bundle=workspace / "portable-bundle",
        expected_preparation_sha256=source_pin,
        dispatch_runtime={
            "mode": "offline-rehearsal/v1",
            "runtime": Path(sys.executable).parent.parent,
            "python": Path(sys.executable),
            "expected_runtime_sha256": "3" * 64,
            "state_root": managed.budget.host.root,
        },
    )
    policies = {
        member.name: digest(asdict(member.binding))
        for member in managed.budget.spec.members
    }
    catalog = MixedPoolProfile(
        kind="mixed-swarm/v1",
        mode="offline-rehearsal/v1",
        name=mapping.name,
        project=f.project,
        mapping_sha256=digest(mapping.model_dump(mode="json")),
        preparation_sha256=source_pin,
        candidate_sha256="4" * 64,
        run_spec_sha256=managed.budget.spec.digest,
        member_policies=policies,
        max_seconds=managed.budget.spec.work_seconds,
    )
    config = RunnerConfig(
        project=f.project,
        url=f.origin,
        runner_id=runner_id,
        name="Mixed native offline fixture",
        credential_file=workspace / "unused-real-credential.json",
        state=workspace / "runner",
        mixed_profiles=[mapping],
    )
    config.state.mkdir(mode=0o700)
    executions, reports, requests, handlers, starts = [], [], [], {}, []
    native_reports = []
    engines = []

    def prepare(services, pin, bundle, host, context):
        # Portable installation boundary only; separate Taskvalet tests exercise
        # real private manifest/root/runtime verification and drift rejection.
        snapshot = host.status(managed.budget.spec.run_id)
        return MixedSSHProfile.model_validate_json(
            json.dumps(
                {
                    "format": "taskvalet.mixed-ssh-profile/v1",
                    "execution": context,
                    "host_state_root": str(host.root),
                    "service_preparation_root": str(services),
                    "bundle_root": str(bundle),
                    "preparation_sha256": pin,
                    "candidate_sha256": catalog.candidate_sha256,
                    "spec": managed.budget.spec.model_dump(mode="json"),
                    "lifetime": {
                        k: v
                        for k, v in snapshot.items()
                        if k == "boot" or k.endswith("_deadline")
                    },
                    "member_policies": policies,
                }
            )
        )

    class PortableKernel:
        """Simulate thirteen Linux units; use real managed native resource cleanup."""

        def __init__(self):
            self.finished = False
            self.result = None

        def units(self):
            return [
                {
                    "slot_id": slot,
                    "unit": unit,
                    "active": False,
                    "cgroup_empty": True,
                }
                for slot, unit in catalog.unit_slots().items()
            ]

        def start(self, context, seconds):
            if (
                hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
                != source_pin
            ):
                raise ValueError("Pinned native driver changed")
            starts.append(context["execution_id"])
            managed.budget.ledger.begin_rehearsal(clock=managed.budget.clock)
            native_reports.append(
                run_bound_native_trial(context, managed, workspace / "native")
            )
            self.result = MixedDriverResult.model_validate_json(
                (Path(context["directory"]) / "driver-result.json").read_bytes()
            )
            self.finished = True

        def observe(self):
            return {
                "units": self.units(),
                "controller_active": False,
                "finished": self.finished,
                "successful": True,
            }

        def stop(self, bound):
            cleanup = managed.cancel()
            return {
                "units": self.units(),
                "jobs_stopped": cleanup["complete"],
                "accounting_reconciled": managed.status()["unsettled_calls"]
                == 0,
                "sealed_driver_exit": self.finished,
                "artifacts": (
                    [
                        pin.model_dump(mode="json")
                        for pin in self.result.artifacts
                    ]
                    if self.result
                    else []
                ),
            }

    class NativeExecution(MixedHostExecution):
        """Keep the real executor/journal while replacing only kernel side effects."""

        def __init__(self, directory, execution, profile, **kwargs):
            super().__init__(
                directory,
                execution,
                profile,
                host=PortableKernel(),
                clock=managed.budget.clock,
                **kwargs,
            )
            engines.append(self)

    class SharedHTTP:
        """Keep real credential, revision, dispatch and report API transactions."""

        def __init__(self, *args, **kwargs):
            pass

        def request(self, method, path, json=None):
            requests.append((method, path))
            if len(requests) > 40:
                raise AssertionError(
                    "Shared offline runner exceeded its stop rule"
                )
            response = runner_client.request(method, path, json=json)
            if path.endswith("/pool-runners") and response.is_success:
                payload = response.json()
                start = f.owner.post(
                    f.prefix + "/compute/pools",
                    json={
                        "request_id": str(uuid4()),
                        "runner_id": runner_id,
                        "profile_sha256": payload["profiles"][0]["sha256"],
                        "seconds": managed.budget.spec.work_seconds,
                    },
                )
                assert start.status_code == 202, start.text
                executions.append(start.json())
            if path.endswith("/report") and response.is_success:
                reports.append(response.json())
                if reports[-1]["terminal"]:
                    handlers[signal.SIGTERM](signal.SIGTERM, None)
            return response

        def close(self):
            pass

    def signals(sig, handler):
        previous = handlers.get(sig)
        handlers[sig] = handler
        return previous

    monkeypatch.setattr(
        MixedProfileMapping, "catalog", lambda self: catalog.public()
    )
    monkeypatch.setattr("taskvalet.mixed_runner.prepare_profile", prepare)
    monkeypatch.setattr(
        "taskvalet.ssh_pool_host.binding", lambda selected: binding
    )
    monkeypatch.setattr(
        "taskvalet.swarm_host.linux.host_clock", managed.budget.clock
    )
    monkeypatch.setattr(
        pool_runner, "host_identity", lambda: binding["host_id"]
    )
    monkeypatch.setattr(pool_runner, "credential_headers", lambda *a: {})
    monkeypatch.setattr(pool_runner, "MixedHostExecution", NativeExecution)
    monkeypatch.setattr(
        pool_runner,
        "httpx",
        SimpleNamespace(
            Client=SharedHTTP,
            HTTPStatusError=httpx.HTTPStatusError,
            HTTPError=httpx.HTTPError,
        ),
    )
    monkeypatch.setattr(
        pool_runner,
        "signal",
        SimpleNamespace(
            signal=signals, SIGTERM=signal.SIGTERM, SIGINT=signal.SIGINT
        ),
    )
    pool_runner._run_locked(config)
    assert len(starts) == len(executions) == 1
    assert reports[-1]["terminal"]
    report = {
        "shared_execution": reports[-1],
        "native": native_reports[0],
        "dispatches": len(starts),
        "api_requests": len(requests),
        "actual_model_spend_micro_usd": 0,
        "kernel_boundary": "simulated; native Linux qualification remains pending",
        "installation_boundary": "portable descriptor; installed-byte verification tested separately",
    }
    save_private(workspace / "shared-result.json", report)
    return report
