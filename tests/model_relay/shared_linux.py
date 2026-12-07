"""Attach the disposable Linux driver to one already admitted shared run.

This module cannot create a task, actor, ledger, admission or work lifetime.
Only the fixture's original private attachment may cross the controller fork.
"""

from __future__ import annotations

import copy
import json
import math
import os
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from taskvalet.mixed_runner import open_driver_run, verify_driver_context
from taskvalet.models import TaskError
from taskvalet.swarm_host.inventory import Inventory
from taskvalet.swarm_run import ClockReading, RunRefused

from .shared_linux_attachment import (
    _check_fixture_database,
    _private_bytes,
)
from .shared_linux_attachment import driver_source as driver_source
from .shared_linux_attachment import export_attachment as export_attachment
from .shared_linux_attachment import restore_attachment as restore_attachment

__all__ = ["driver_source", "export_attachment", "restore_attachment"]


class SharedLinuxRun:
    """Retain the authenticated dispatch, original clocks and exact service set."""

    def __init__(self, context: dict, budget: Any) -> None:
        """Check existing admission before attaching any Linux resource handle."""
        self.context = copy.deepcopy(context)
        self.origin = verify_driver_context(self.context)
        require_original_host(self.context)
        self._clock = budget.clock
        self.spec = self.origin.spec
        if (
            self.spec != budget.spec
            or str(budget.host.root) != self.origin.host_state_root
            or budget.ledger.specification() != self.spec
        ):
            raise RunRefused(
                "Shared Linux attachment differs from original run"
            )
        self.ledger = open_driver_run(self.context, clock=self._clock)
        snapshot = self.ledger.snapshot()
        if snapshot["state"] != "rehearsing" or snapshot["calls"]:
            raise RunRefused("Shared Linux run must be admitted and unused")
        self.units = frozenset(self.context["units"].values())
        self.inventory = Inventory(self.ledger)
        self.check_inventory()
        controller = self.inventory.prefix + "controller.service"
        if any(
            item["id"] != controller
            for item in self.inventory.resources("unit")
        ):
            raise RunRefused(
                "Shared Linux inventory has already started members"
            )
        marker = Path(self.context["directory"]) / "linux-driver-intent.json"
        try:
            descriptor = os.open(
                marker,
                os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
                0o600,
            )
        except FileExistsError:
            raise RunRefused(
                "Shared Linux attachment has already been attempted"
            ) from None
        with os.fdopen(descriptor, "w") as stream:
            json.dump({"context_sha256": self.context["sha256"]}, stream)
            stream.flush()
            os.fsync(stream.fileno())

    def check_inventory(self) -> None:
        """Keep every inventoried unit inside the admitted thirteen-service set."""
        if any(
            item["id"] not in self.units
            for item in self.inventory.resources("unit")
        ):
            raise RunRefused("Shared Linux inventory differs from catalog")

    def validate_current(self) -> None:
        """Reopen canonical state before entering any ledger transaction."""
        try:
            ledger = open_driver_run(self.context, clock=self._clock)
        except (OSError, ValueError, RuntimeError, TaskError) as error:
            raise RunRefused(
                "Original shared Linux work is unavailable"
            ) from error
        if ledger.specification() != self.spec:
            raise RunRefused("Original shared Linux ledger changed")
        self.check_inventory()

    def work_clock(self) -> ClockReading:
        """Read clipped clocks without nesting SQLite transactions in callbacks."""
        at = self._clock()
        if (
            at.boot != self.origin.lifetime.boot
            or at.monotonic >= self.context["work_monotonic_deadline"]
            or at.wall >= self.context["work_wall_deadline"]
        ):
            raise RunRefused("Original shared Linux work cutoff expired")
        return at

    def remaining(self) -> float:
        """Clip every blocking work observation to both admitted clock domains."""
        at = self.work_clock()
        return min(
            self.context["work_monotonic_deadline"] - at.monotonic,
            self.context["work_wall_deadline"] - at.wall,
        )

    def start(
        self,
        host: Any,
        label: str,
        arguments: list[str],
        properties: list[str],
        *,
        seconds: float,
    ) -> tuple[str, bool]:
        """Start only an original catalog service; do not renew its cutoff."""
        unit = self.inventory.prefix + label + ".service"
        if unit not in self.units:
            raise RunRefused("Shared Linux service is outside the catalog")
        self.validate_current()
        at = self.work_clock()
        if label == "guardian":
            left = min(
                self.origin.lifetime.cleanup_monotonic_deadline - at.monotonic,
                self.origin.lifetime.cleanup_wall_deadline - at.wall,
            )
        else:
            left = self.remaining()
        if not math.isfinite(seconds) or seconds <= 0 or left <= 0:
            raise RunRefused("Original shared Linux service cutoff expired")
        actual, fresh = host.start(
            label, arguments, properties, seconds=min(seconds, left)
        )
        if actual != unit or not fresh:
            raise RunRefused("Shared Linux service start is uncertain")
        self.check_inventory()
        return actual, fresh

    def budget(self, original: Any) -> SimpleNamespace:
        """Use the same original state and tokens behind the clipped work clock."""
        values = dict(vars(original))
        values.update(ledger=self.ledger, clock=self.work_clock)
        return SimpleNamespace(**values)


class CatalogHost:
    """Apply shared labels and deadlines around the existing Linux backend."""

    def __init__(self, run: SharedLinuxRun, host: Any) -> None:
        """Retain the existing backend; never allocate another service namespace."""
        self.run, self.host = run, host

    def start(self, *args: Any, **kwargs: Any) -> tuple[str, bool]:
        """Require an exact catalog service before invoking the Linux backend."""
        return self.run.start(self.host, *args, **kwargs)

    def properties(self, *args: Any, **kwargs: Any) -> dict:
        """Observe only this run's admitted services."""
        if not args or args[0] not in self.run.units:
            raise RunRefused("Shared Linux observation is outside catalog")
        kwargs["timeout"] = min(kwargs.get("timeout", 2), self.run.remaining())
        return self.host.properties(*args, **kwargs)


def clipped_clock(context: dict, clock: Any) -> Any:
    """Retain the shared earlier cutoff in an independent metered relay process."""
    origin = verify_driver_context(context)

    def read() -> ClockReading:
        at = clock()
        if (
            at.boot != origin.lifetime.boot
            or at.monotonic >= context["work_monotonic_deadline"]
            or at.wall >= context["work_wall_deadline"]
        ):
            raise RunRefused("Original shared relay work cutoff expired")
        return at

    return read


def fence_original(context: dict) -> bool:
    """Fence lost original accounting, but never a known replacement namespace."""
    from taskvalet.swarm_host.manager import HostRuns
    from taskvalet.swarm_run import RunLedger

    origin = verify_driver_context(context)
    require_original_host(context)
    root = Path(origin.host_state_root)
    if not root.is_dir():
        return False
    try:
        record, spec, initial = HostRuns(root)._identity(origin.spec.run_id)
        if (
            not record["ready"]
            or spec != origin.spec
            or initial.boot != origin.lifetime.boot
            or initial.monotonic + spec.work_seconds
            != origin.lifetime.work_monotonic_deadline
            or initial.wall + spec.work_seconds
            != origin.lifetime.work_wall_deadline
            or initial.monotonic + spec.cleanup_seconds
            != origin.lifetime.cleanup_monotonic_deadline
            or initial.wall + spec.cleanup_seconds
            != origin.lifetime.cleanup_wall_deadline
        ):
            return False
    except (OSError, ValueError, RuntimeError):
        return False
    directory = root / origin.spec.run_id
    try:
        ledger = RunLedger(directory, timeout=0.1)
        if ledger.specification() != origin.spec or any(
            ledger.snapshot()[k] != v
            for k, v in origin.lifetime.model_dump().items()
        ):
            return False
    except Exception:
        # The immutable registry still establishes original namespace ownership.
        # A missing/locked accounting file must not prevent the external fence.
        pass
    RunLedger.seal_directory_stop(directory, "Shared Linux stop")
    return True


def require_original_host(context: dict) -> None:
    """Require the original physical host before granting work or stop authority."""
    from taskvalet.lean_pool import host_identity

    origin = verify_driver_context(context)
    if host_identity() != origin.execution.ssh.host_id:
        raise RunRefused("Original shared Linux host identity differs")


def main(
    *, attachment: Path, expected_sha256: str, readiness_only: bool = False
) -> None:
    """Run only the pinned synthetic Linux continuation after shared admission."""
    import argparse

    from taskvalet.swarm_host.linux import host_clock
    from taskvalet.swarm_host.notebook_profile import save_private

    from .linux_native import LinuxNativeController

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--context", type=Path, required=True)
    args = parser.parse_args()
    context = json.loads(_private_bytes(args.context, 1024**2))
    require_original_host(context)
    trial, budget, prepared = restore_attachment(
        context, attachment, expected_sha256, clock=host_clock
    )
    directory = Path(context["directory"])
    try:
        if prepared is None:
            raise RunRefused("Pinned Linux runtime roots are required")
        controller = LinuxNativeController(
            trial,
            prepared,
            "normal",
            shared_context=context,
            original_budget=budget,
        )
        report = controller.run(readiness_only=readiness_only)
        summary = {
            "readiness_only": readiness_only,
            "native_members": 5,
            "model_spend_micro_usd": 0,
            "formal_verification": False,
            "remote_qualified": False,
        }
        if not readiness_only:
            summary.update(
                {
                    key: report[key]
                    for key in (
                        "selected_only",
                        "owner_queue_unchanged",
                        "cross_team_reuse",
                    )
                }
            )
        save_private(directory / "linux-summary.json", summary)
    finally:
        try:
            # Do not mutate SQLite here: it may have been replaced during work.
            # The independent guardian reconciles only original-spec state.
            fence_original(context)
        finally:
            trial.stack.close()


def shared_guardian(config: dict) -> None:
    """Reuse original shared cleanup and publish its result independently."""
    import hashlib
    from dataclasses import asdict

    from taskvalet.mixed_systemd import (
        DriverCleanup,
        MixedDriverResult,
        MixedSystemdHost,
    )
    from taskvalet.pool_models import MixedPoolProfile
    from taskvalet.swarm_host.fixture_services import cancel_until
    from taskvalet.swarm_host.linux import host_clock, process_identity
    from taskvalet.swarm_host.notebook_profile import save_private
    from taskvalet.swarm_host.recovery import sealed_resources
    from taskvalet.swarm_run import RunLedger

    context = config["shared_context"]
    origin = verify_driver_context(context)
    require_original_host(context)
    ledger_path = Path(origin.host_state_root) / origin.spec.run_id
    if (
        config["spec"] != origin.spec.model_dump(mode="json")
        or config["ledger"] != str(ledger_path)
        or config["compute_db"]
        != str(Path(origin.host_state_root).parent / "compute.sqlite3")
        or config["boot"] != origin.lifetime.boot
    ):
        raise RunRefused("Shared guardian is not bound to the original run")
    original = origin.lifetime.model_dump()
    snapshot = {**original, "spec_sha256": origin.spec.digest}
    if config["initial_snapshot"] != {**config["initial_snapshot"], **snapshot}:
        raise RunRefused("Shared guardian initial clocks changed")
    network_requested = (
        config.get("job_transport", "fixture-db/v1") != "fixture-db/v1"
        or "network_attachment" in config
    )
    transport_failure = None
    if network_requested:
        try:
            from .shared_tls_attachment import (
                probe_cleanup_transport,
                read_network_attachment,
            )

            if config.get("job_transport") != "fixture-tls/v1":
                raise RunRefused("Original network job transport differs")
            data = read_network_attachment(
                context, config.get("network_attachment")
            )
            left = min(
                original["cleanup_monotonic_deadline"] - host_clock().monotonic,
                original["cleanup_wall_deadline"] - host_clock().wall,
                2,
            )
            if left <= 0:
                raise TimeoutError(
                    "Original transport readiness cutoff expired"
                )
            probe_cleanup_transport(context, data, left)
        except Exception as error:
            transport_failure = type(error).__name__
    if transport_failure is None:
        save_private(Path(config["ready"]), {"ready": True})
    previous = None
    reason = "transport_unavailable" if transport_failure else None
    while reason is None:
        try:
            if (
                network_requested
                and data["transport"]["format"] == "task004.fixture-tls/v2"
            ):
                from .private_api_route import validate_route

                try:
                    validate_route(
                        Path(data["trial_root"]),
                        data["transport"]["route"],
                        data["transport"]["origin"],
                    )
                except Exception:
                    reason = "control_route_unavailable"
                    break
            at = host_clock()
            ledger = RunLedger(ledger_path, timeout=0.1)
            observed = ledger.snapshot()
            if ledger.specification() != origin.spec or any(
                observed[k] != v for k, v in original.items()
            ):
                reason = "ledger_unavailable"
            elif at.boot != original["boot"] or (
                previous
                and (
                    at.monotonic < previous.monotonic or at.wall < previous.wall
                )
            ):
                reason = "clock_discontinuity"
            elif (
                process_identity(config["controller_pid"])
                != config["controller_start"]
            ):
                reason = "controller_lost"
            elif (
                at.monotonic >= context["work_monotonic_deadline"]
                or at.wall >= context["work_wall_deadline"]
            ):
                reason = "work_deadline"
            elif observed["state"] in {"cancelled", "fenced"}:
                reason = observed["state"]
            elif (ledger_path / "dispatch-fenced").exists():
                reason = "dispatch_fenced"
            previous = at
        except Exception:
            reason = "ledger_unavailable"
        if reason is None:
            time.sleep(0.1)

    def cleanup_clock():
        try:
            return host_clock()
        except Exception:
            return ClockReading("unavailable", time.monotonic(), time.time())

    at = cleanup_clock()
    left = min(
        original["cleanup_monotonic_deadline"] - at.monotonic,
        original["cleanup_wall_deadline"] - at.wall,
    )
    if at.boot != original["boot"] or left <= 0:
        left = 5  # Stop-only emergency ceiling, never a new work lifetime.
    bound = {
        "monotonic": at.monotonic + left,
        "wall": at.wall + left,
        "ceiling_monotonic": time.monotonic() + left,
        "ceiling_wall": time.time() + left,
    }
    # Seal before signalling; then prove controller death before treating an
    # absent local submission as cancelled. Never race a still-running commit.
    fenced_original = fence_original(context)
    catalog = MixedPoolProfile.model_validate(
        {k: v for k, v in context["catalog"].items() if k != "sha256"}
    )
    execution = SimpleNamespace(
        origin=origin,
        directory=Path(context["directory"]),
        catalog=catalog,
        state={"id": context["execution_id"], "launch_intent": True},
        cleanup_clock=cleanup_clock,
    )
    job_receipt = None

    class ReceiptHost(MixedSystemdHost):
        """Carry only independently confirmed original job cancellations."""

        def _result(self):
            return job_receipt

    def remaining():
        value = min(
            bound["ceiling_monotonic"] - time.monotonic(),
            bound["ceiling_wall"] - time.time(),
        )
        if value <= 0:
            raise TimeoutError(
                "Original shared guardian cleanup cutoff expired"
            )
        return min(2, value)

    from taskvalet.swarm_host.linux import LinuxHost

    known, errors = [], []
    while True:
        records, invalid = sealed_resources(ledger_path, origin.spec)
        owned = {r["id"] for r in records if r["kind"] == "unit"}
        host = LinuxHost.sealed(
            origin.spec, [r for r in records if r["kind"] == "unit"]
        )
        errors, controller_stopped = (
            [],
            process_identity(config["controller_pid"])
            != config["controller_start"],
        )
        prefix = "tv-swarm-" + origin.spec.digest[:20] + "-"
        guardian_unit = prefix + "guardian.service"
        controller_unit = prefix + "controller.service"
        units = [prefix + "relay.service", controller_unit]
        units += sorted(
            (owned & set(context["units"].values()))
            - set(units)
            - {guardian_unit}
        )
        stopped_units = []
        for unit in units:
            label = "controller" if unit == controller_unit else "member"
            if unit not in owned:
                continue
            try:
                host.stop(unit, timeout=remaining())
                stopped_units.append(unit)
                if unit == controller_unit:
                    controller_stopped = True
            except Exception as error:
                errors.append(type(error).__name__)
                if label == "controller":
                    controller_stopped = False
        known = []
        if transport_failure:
            errors.append(transport_failure)
        network_data = None
        if network_requested:
            try:
                from .shared_tls_attachment import read_network_attachment

                if config.get("job_transport") != "fixture-tls/v1":
                    raise RunRefused("Original network job transport differs")
                network_data = read_network_attachment(
                    context, config.get("network_attachment")
                )
            except Exception as error:
                errors.append(type(error).__name__)
        if controller_stopped:
            for item in records:
                if item["kind"] != "job":
                    continue
                try:
                    if network_requested:
                        if network_data is None:
                            raise RunRefused(
                                "Original network cleanup transport unavailable"
                            )
                        from .shared_tls_attachment import cancel_attached_job

                        cancel_attached_job(
                            context, network_data, item, remaining()
                        )
                    else:
                        _check_fixture_database(
                            Path(config["compute_db"]),
                            {"compute_jobs", "compute_workers"},
                        )
                        cancel_until(
                            origin.spec,
                            Path(config["compute_db"]),
                            item,
                            remaining(),
                        )
                    known.append(item["id"])
                except Exception as error:
                    errors.append(type(error).__name__)
        else:
            errors.append("ControllerExitUnconfirmed")
        jobs = DriverCleanup(
            complete=not invalid and not errors, jobs=known, errors=errors
        )
        job_receipt = MixedDriverResult(
            format="taskvalet.mixed-driver-result/v1",
            context_sha256=context["sha256"],
            execution_id=context["execution_id"],
            state="failed",
            cleanup=jobs,
        )
        try:
            result = ReceiptHost(execution).stop(bound, stop_guardian=False)
        except Exception as error:
            result = {
                "jobs_stopped": False,
                "accounting_reconciled": False,
                "cleanup_error": type(error).__name__,
            }
        if not fenced_original:
            result["accounting_reconciled"] = False
        if (
            result["jobs_stopped"]
            and result["accounting_reconciled"]
            and not errors
            and not invalid
        ):
            break
        if (
            min(
                bound["ceiling_monotonic"] - time.monotonic(),
                bound["ceiling_wall"] - time.time(),
            )
            <= 0
        ):
            break
        delay = min(
            0.1,
            bound["ceiling_monotonic"] - time.monotonic(),
            bound["ceiling_wall"] - time.time(),
        )
        if delay > 0:
            time.sleep(delay)
    result["known_units_stopped"] = stopped_units
    result["trigger"] = {"reason": reason, "at": asdict(at)}
    save_private(Path(config["receipt"]), result)
    artifacts = []
    state = "failed"
    target = Path(context["directory"]) / "linux-summary.json"
    if (
        target.exists()
        and result["jobs_stopped"]
        and result["accounting_reconciled"]
    ):
        raw = _private_bytes(target, 65536)
        summary = json.loads(raw)
        if (
            (
                summary.get("readiness_only") is True
                or (
                    summary.get("selected_only") is True
                    and summary.get("owner_queue_unchanged") is True
                    and summary.get("cross_team_reuse") is True
                )
            )
            and summary.get("native_members") == 5
            and summary.get("model_spend_micro_usd") == 0
            and summary.get("formal_verification") is False
            and summary.get("remote_qualified") is False
        ):
            state = "complete"
            artifacts = [
                {
                    "name": target.name,
                    "size": len(raw),
                    "sha256": hashlib.sha256(raw).hexdigest(),
                }
            ]
    final = MixedDriverResult(
        format="taskvalet.mixed-driver-result/v1",
        context_sha256=context["sha256"],
        execution_id=context["execution_id"],
        state=state,
        cleanup=DriverCleanup(
            complete=result["jobs_stopped"]
            and result["accounting_reconciled"]
            and not errors
            and not invalid,
            jobs=known,
            errors=errors,
        ),
        artifacts=artifacts,
    )
    save_private(
        Path(context["directory"]) / "driver-result.json",
        final.model_dump(mode="json"),
    )


if __name__ == "__main__":
    import sys

    if len(sys.argv) != 3 or sys.argv[1] != "guardian":
        raise RunRefused("Use the pinned wrapper or explicit shared guardian")
    shared_guardian(json.loads(Path(sys.argv[2]).read_bytes()))
