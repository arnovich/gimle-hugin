"""Installed emergency recovery of exact owned units; no provider or live task API."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path


def verify_recovery(
    receipt: dict, reason: str, *, units_stopped: bool, unrelated_alive: bool
) -> None:
    """Keep unreconciled accounting explicitly incomplete even after kernel stops."""
    if (
        receipt.get("complete") is not False
        or receipt.get("resources_stopped") is not True
        or receipt.get("trigger", {}).get("reason") != reason
        or not units_stopped
        or not unrelated_alive
    ):
        raise ValueError(
            "Emergency recovery evidence is incomplete or overstated"
        )


def close_recovery_stack(stack, *, allow_accounting_failure: bool) -> bool:
    """Finish every teardown callback and retain expected accounting uncertainty."""
    try:
        stack.close()
    except sqlite3.DatabaseError:
        if not allow_accounting_failure:
            raise
        return True
    return False


def run(root: Path, scenario: str) -> dict:
    """Exercise the original independent guardian with real monitor failures."""
    from taskvalet.swarm_host.fixture_services import save
    from taskvalet.swarm_host.inventory import Inventory
    from taskvalet.swarm_host.linux import (
        LinuxHost,
        host_clock,
        process_identity,
    )

    from .coordination import CoordinationTrial
    from .coordination_native import make_budget
    from .worker_exit import wait_for

    if sys.platform != "linux" or os.geteuid() != 0 or root.exists():
        raise ValueError("Use a new private administrator Linux recovery root")
    if not root.is_absolute() or not root.parent.name.startswith(
        "task004-worker-exit-"
    ):
        raise ValueError("Use the isolated worker-exit namespace")
    if scenario not in {
        "ledger-lock",
        "ledger-corrupt",
        "torn-inventory",
        "clock-fault",
    }:
        raise ValueError("Unknown isolated recovery scenario")
    root.mkdir(mode=0o700)
    trial = CoordinationTrial(root / "trial")
    blocker = None
    unrelated = None
    budget = None
    report = None
    try:
        budget = make_budget(
            trial,
            prepare_only=True,
            clock=host_clock,
            run_id=scenario,
            budget_micro_usd=2_000_000,
            work_seconds=60,
            cleanup_seconds=90,
        )
        budget.host.submit(scenario, rehearsal=True)
        ledger = budget.ledger
        spec, snapshot = budget.spec, ledger.snapshot()
        host = LinuxHost(ledger)
        inventory = Inventory(ledger)
        receipt = root / "guardian-cleanup.json"
        ready = root / "guardian.ready"
        config = root / "guardian.json"
        save(
            config,
            {
                "profile": "synthetic/v1",
                "spec": spec.model_dump(mode="json"),
                "initial_snapshot": snapshot,
                "ledger": str(ledger._directory),
                "compute_db": str(trial.fixture.queue.path),
                "controller_pid": os.getpid(),
                "controller_start": process_identity(os.getpid()),
                "boot": host_clock().boot,
                "ready": str(ready),
                "receipt": str(receipt),
            },
        )
        properties = [
            "PrivateNetwork=yes",
            "NoNewPrivileges=yes",
            "KillMode=control-group",
            "TimeoutStopSec=2",
            "UMask=0077",
            "MemoryMax=1G",
            "TasksMax=64",
            "StandardOutput=null",
            "StandardError=journal",
        ]
        guardian_properties = list(properties)
        if scenario == "clock-fault":
            clock_file = root / "boot-id"
            clock_file.write_text(snapshot["boot"] + "\n")
            clock_file.chmod(0o600)
            guardian_properties.append(
                "BindReadOnlyPaths="
                + str(clock_file)
                + ":/proc/sys/kernel/random/boot_id"
            )
        host.start(
            "guardian",
            [
                sys.executable,
                "-I",
                "-B",
                "-m",
                "taskvalet.swarm_host.fixture_services",
                "guardian",
                str(config),
            ],
            guardian_properties,
            seconds=90,
        )
        wait_for(ready.is_file)
        host.start(
            "relay",
            [sys.executable, "-I", "-B", "-c", "import time;time.sleep(120)"],
            properties,
            seconds=90,
        )
        marker = root / "descendant.json"
        code = """import os,signal,sys,json,time
from pathlib import Path
child=os.fork()
if child==0:
 os.setsid();signal.signal(signal.SIGTERM,signal.SIG_IGN)
 Path(sys.argv[1]).write_text(json.dumps({'pid':os.getpid()}))
while True:time.sleep(1)
"""
        host.start(
            "member",
            [sys.executable, "-I", "-B", "-c", code, str(marker)],
            properties,
            seconds=90,
        )
        wait_for(marker.is_file)
        descendant = json.loads(marker.read_bytes())["pid"]
        if process_identity(descendant) is None:
            raise ValueError("Detached member descendant was not active")
        unrelated = subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", "import time;time.sleep(120)"],
            start_new_session=True,
        )
        units = inventory.resources("unit")
        if scenario == "torn-inventory":
            with (ledger._directory / "owned-sealed.jsonl").open(
                "ab"
            ) as stream:
                stream.write(b'{"torn"')
                stream.flush()
                os.fsync(stream.fileno())
        if scenario == "ledger-corrupt":
            original = ledger._path.read_bytes()
            backup = root / "original-ledger.sqlite3"
            backup.write_bytes(original)
            backup.chmod(0o600)
            with ledger._path.open("r+b") as stream:
                stream.write(b"INVALID-SQLITE!!")
                stream.flush()
                os.fsync(stream.fileno())
        elif scenario == "clock-fault":
            with clock_file.open("r+b") as stream:
                stream.write(b"\xff")
                stream.flush()
                os.fsync(stream.fileno())
        else:
            blocker = sqlite3.connect(ledger._path, isolation_level=None)
            blocker.execute("BEGIN IMMEDIATE")
        wait_for(receipt.is_file, 20)
        result = json.loads(receipt.read_bytes())
        # Inspect sealed names without reading a corrupt/locked ledger again.
        sealed_host = LinuxHost.sealed(spec, units)

        def stopped():
            for unit in units:
                state = sealed_host.properties(unit["id"])
                if (
                    state.get("ActiveState") not in {"inactive", "failed"}
                    or int(state.get("MainPID", -1))
                    or int(state.get("ControlPID", -1))
                ):
                    return False
            return True

        wait_for(stopped)
        verify_recovery(
            result,
            (
                "clock_unavailable"
                if scenario == "clock-fault"
                else "ledger_unavailable"
            ),
            units_stopped=stopped(),
            unrelated_alive=unrelated.poll() is None,
        )
        if process_identity(descendant) is not None:
            raise ValueError("An owned detached descendant survived recovery")
        if not (ledger._directory / "dispatch-fenced").exists():
            raise ValueError(
                "Monitor loss did not establish the external dispatch fence"
            )
        report = {
            "scenario": scenario,
            "independent_emergency_stop": True,
            "owned_units_stopped": len(units),
            "detached_descendant_stopped": True,
            "unrelated_process_survived": True,
            "accounting_reconciled": False,
            "cleanup_complete": False,
            "resources_stopped": True,
            "original_spec_sha256": spec.digest,
            "original_deadlines": {
                k: v for k, v in snapshot.items() if "deadline" in k
            },
            "actual_model_spend_micro_usd": 0,
            "launch_allowed": False,
            "production_qualified": False,
        }
    finally:
        if blocker is not None:
            blocker.rollback()
            blocker.close()
        if unrelated is not None:
            if unrelated.poll() is None:
                unrelated.kill()
            unrelated.wait(timeout=5)
        failed_accounting = close_recovery_stack(
            trial.stack,
            allow_accounting_failure=scenario == "ledger-corrupt"
            and report is not None,
        )
    report["expected_accounting_teardown_failure"] = failed_accounting
    save(root / "result.json", report)
    return report


if __name__ == "__main__":
    print(json.dumps(run(Path(sys.argv[1]), sys.argv[2])))
