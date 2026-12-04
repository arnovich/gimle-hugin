"""Remote preparation never turns local component evidence into launch authority."""

import pytest

pytest.importorskip("taskvalet")


def test_remote_plan_retains_every_shared_case_without_admission():
    """The Task048 Lean backend cannot silently become a mixed-agent profile."""
    from taskvalet.swarm_host.mixed_qualification import CASES

    from .remote_qualification import prepare_remote

    plan = prepare_remote({"local_component": "a" * 64})
    assert {case["id"] for case in plan["cases"]} == {key for key, _ in CASES}
    assert all(case["status"] == "not_qualified" for case in plan["cases"])
    assert plan["launch_allowed"] is False
    assert plan["production_qualified"] is False
    assert plan["approved_ssh_binding"] is None
    assert plan["hosting_contract"] == "ssh-hetzner"


@pytest.mark.parametrize("field", ["host_id", "runner_id", "config_sha256"])
def test_remote_binding_never_accepts_a_second_host_or_changed_profile(
    ssh_binding_case, field
):
    """Status or recovery must use the exact previously approved host mapping."""
    from .remote_qualification import verify_binding

    expected, replacement = ssh_binding_case
    verify_binding(expected, expected)
    changed = {**expected, field: replacement[field]}
    with pytest.raises(ValueError):
        verify_binding(expected, changed)


def test_resume_preserves_original_exposure_and_deadlines(managed_trial):
    """Recovery reconciles one run and cannot acquire a fresh spending lifetime."""
    managed_trial.admit()
    budget = managed_trial.budget
    budget.ledger.reserve(
        "lost-native-call", "a_hugin", "a" * 64, clock=budget.clock
    )
    before = budget.ledger.snapshot()
    resumed = budget.host.resume(budget.spec.run_id)
    for key in (
        "run_id",
        "calls",
        "exposure_micro_usd",
        "work_monotonic_deadline",
        "cleanup_monotonic_deadline",
    ):
        assert resumed[key] == before[key]
    assert resumed["state"] == "fenced"
