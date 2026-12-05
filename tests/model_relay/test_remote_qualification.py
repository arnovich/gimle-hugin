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


def test_shared_mixed_profile_prepares_all_remote_gates(mixed_ssh_profile):
    """A pinned descriptor supplies references but never installed-host approval."""
    from .remote_qualification import prepare_remote

    profile = mixed_ssh_profile
    result = prepare_remote(
        {"local_component": "a" * 64},
        profile=profile,
        expected_profile_sha256=profile.digest,
    )
    assert result["profile_sha256"] == profile.digest
    assert result["prepared_execution"] == profile.execution.model_dump(
        mode="json"
    )
    assert len(result["cases"]) == 12
    assert len(result["additional_gates"]) == 2
    assert result["approved_ssh_binding"] is None
    assert not result["qualification_ready"] and not result["launch_allowed"]


@pytest.mark.parametrize("pin", [None, "0" * 64])
def test_shared_profile_needs_independently_retained_pin(
    mixed_ssh_profile, pin
):
    """A changed descriptor pin cannot replace the independently retained one."""
    from .remote_qualification import prepare_remote

    with pytest.raises(ValueError):
        prepare_remote(
            {}, profile=mixed_ssh_profile, expected_profile_sha256=pin
        )


def test_checked_preparation_delegates_to_shared_fresh_verifier(
    mixed_ssh_profile, managed_trial, monkeypatch
):
    """Hugin does not fork the installed bytes or canonical lifetime validators."""
    from pathlib import Path

    from taskvalet.swarm_host import mixed_ssh_profile as shared

    from .remote_qualification import prepare_bound_remote

    profile = mixed_ssh_profile
    calls = []

    def verify(*args):
        calls.append(args)
        return profile

    monkeypatch.setattr(shared, "verify_profile", verify)
    services, bundle = Path(profile.service_preparation_root), Path(
        profile.bundle_root
    )
    execution = profile.execution.model_dump(mode="json")
    result = prepare_bound_remote(
        {},
        profile,
        profile.digest,
        services,
        bundle,
        managed_trial.budget.host,
        execution,
    )
    assert calls == [
        (
            profile,
            profile.digest,
            services,
            bundle,
            managed_trial.budget.host,
            execution,
        )
    ]
    assert result["profile_sha256"] == profile.digest
    assert not result["qualification_ready"]
