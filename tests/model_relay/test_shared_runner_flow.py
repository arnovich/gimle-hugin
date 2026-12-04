"""The shared lifecycle must carry the actual five-member native fixture offline."""

import os
import sys

import pytest

pytest.importorskip("taskvalet")


@pytest.mark.skipif(
    sys.platform != "darwin"
    or os.environ.get("TASK004_NATIVE_TRANSPORT") != "1",
    reason="Explicit pinned native runtime opt-in required",
)
def test_authenticated_shared_native_handoff(
    managed_trial, tmp_path, monkeypatch
):
    """Actual Hugin/Codex clients reuse original actors through shared dispatch/report."""
    from .shared_runner_flow import run_shared_native_flow

    report = run_shared_native_flow(
        managed_trial, tmp_path / "shared-native", monkeypatch
    )
    assert report["dispatches"] == 1
    shared = report["shared_execution"]
    assert shared["terminal"] and shared["report"]["jobs_stopped"]
    assert shared["report"]["accounting_reconciled"]
    assert len(shared["report"]["units"]) == 13
    assert len(shared["report"]["artifacts"]) == 1
    assert report["native"]["selected_only"]
    assert report["native"]["owner_queue_unchanged"]
    assert len(report["native"]["native_runs"]) == 5
    assert len(report["native"]["managed_cleanup"]["jobs"]) == 2
    assert report["actual_model_spend_micro_usd"] == 0


def test_shared_attachment_requires_existing_host_admission(
    managed_trial, shared_driver_context
):
    """A context document alone does not grant tool/model admission."""
    from taskvalet.swarm_run import RunRefused

    with pytest.raises(RunRefused):
        managed_trial.attach_shared(shared_driver_context)
    assert managed_trial.status()["state"] == "prepared"


def test_shared_attachment_preserves_original_admitted_lifetime(
    managed_trial, shared_driver_context
):
    """The native bridge attaches without submitting or renewing accounting again."""
    managed = managed_trial
    managed.budget.host.submit(managed.budget.spec.run_id, rehearsal=True)
    before = managed.status()
    managed.attach_shared(shared_driver_context)
    assert managed.status() == before
    assert managed.provider("a_hugin").definitions()


def test_shared_attachment_refuses_a_previously_used_lifetime(
    managed_trial, shared_driver_context
):
    """Unknown exposure is retained, never treated as another first attachment."""
    from taskvalet.swarm_run import RunRefused

    managed = managed_trial
    managed.budget.host.submit(managed.budget.spec.run_id, rehearsal=True)
    managed.budget.ledger.reserve(
        "previous", "a_hugin", "a" * 64, clock=managed.budget.clock
    )
    before = managed.status()
    with pytest.raises(RunRefused):
        managed.attach_shared(shared_driver_context)
    assert managed.status() == before
