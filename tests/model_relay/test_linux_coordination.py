"""Linux rehearsal preparation retains one original ledger and clock domain."""

import time

import pytest

pytest.importorskip("taskvalet.swarm_host.native_bootstrap")
from taskvalet.swarm_run import ClockReading  # noqa: E402

from .coordination_native import make_budget  # noqa: E402


def test_linux_budget_uses_explicit_original_host_clock(coordination_trial):
    """The Linux adapter cannot start a second lifetime from a fixture boot ID."""

    def clock() -> ClockReading:
        return ClockReading("linux-test-boot", time.monotonic(), time.time())

    budget = make_budget(
        coordination_trial,
        prepare_only=True,
        clock=clock,
        run_id="linux-native-fixture",
        budget_micro_usd=2_000_000,
        work_seconds=30,
        cleanup_seconds=60,
    )
    budget.host.submit(budget.spec.run_id, rehearsal=True)
    before = budget.ledger.snapshot()
    budget.host.prepare(budget.spec)
    assert budget.host.open(budget.spec.run_id).snapshot() == before
    assert before["boot"] == "linux-test-boot"
    assert 0 < before["work_monotonic_deadline"] - clock().monotonic <= 30
    assert budget.spec.budget_micro_usd == 2_000_000
    assert {
        m.name: m.binding for m in budget.spec.members
    } == coordination_trial.bindings
    assert all(m.max_jobs <= 2 for m in budget.spec.members)


def test_witness_refuses_replaced_guardian(linux_witness_case):
    """An active unit name does not authorize a different process incarnation."""
    import pytest
    from taskvalet.swarm_run import RunRefused

    case = linux_witness_case
    assert case.witness.check() == case.scope
    case.starts[202] = "replacement-start"
    with pytest.raises(RunRefused):
        case.witness.check()


def test_witness_refuses_missing_relay(linux_witness_case):
    """A dead relay cannot lend its cached scope to a native frontend."""
    import pytest
    from taskvalet.swarm_run import RunRefused

    case = linux_witness_case
    case.states["relay.service"]["ActiveState"] = "inactive"
    with pytest.raises(RunRefused):
        case.witness.check()


def test_relay_uses_explicit_private_socket(managed_trial, private_relay_path):
    """The independent unit can expose one pinned socket parent to frontends."""
    from .coordination_native import CoordinationProvider
    from .metered_gateway import MeteredGateway
    from .unix_relay import UnixRelay

    managed_trial.admit()
    path = private_relay_path
    directory = path.parent
    with CoordinationProvider(managed_trial.trial, "a_hugin") as upstream:
        core = MeteredGateway(managed_trial.budget, upstream)
        with UnixRelay(core, path=path) as relay:
            assert relay.path == path
            assert path.is_socket()
    assert not path.exists()
    assert directory.is_dir()


def test_planning_rpc_uses_existing_closed_envelope(remote_trial_case):
    """The actual Endpoint must accept the client before invoking planning state."""
    assert remote_trial_case.call("state") == {
        "definitions": [{"name": "fixture-tool"}],
        "calls": [],
    }


@pytest.mark.parametrize(
    "fault_evidence_case",
    ["deadline", "uncertain", "cancel", "controller-loss"],
    indirect=True,
)
def test_fault_requires_specific_evidence(fault_evidence_case):
    """Generic failed startup cannot satisfy a named failure rehearsal."""
    from taskvalet.swarm_run import RunRefused

    from .linux_native import validate_fault

    case = fault_evidence_case
    args = (case.scenario, case.cleanup, case.snapshot)
    validate_fault(
        *args,
        holding=case.holding,
        injection=case.injection,
        uncertain=case.uncertain,
    )
    with pytest.raises(RunRefused):
        validate_fault(*args, holding=None, injection=None, uncertain=None)


def test_cancel_and_controller_loss_share_the_held_work_handshake():
    """Every externally injected fault must first arm the actual native worker."""
    from .linux_native import HELD_SCENARIOS

    assert {"cancel", "controller-loss", "deadline"} == HELD_SCENARIOS


def test_visible_connectable_relay_is_not_reported_hidden(private_relay_path):
    """Opening a socket as a file cannot substitute for connection testing."""
    from taskvalet.swarm_host.ipc import Endpoint

    from .linux_native import unix_reachable

    with Endpoint(private_relay_path, lambda envelope: {}):
        assert unix_reachable(str(private_relay_path))
    assert not unix_reachable(str(private_relay_path))


@pytest.mark.parametrize(
    "fault_evidence_case",
    ["deadline", "uncertain", "cancel", "controller-loss"],
    indirect=True,
)
def test_fault_rejects_an_unrelated_early_failure(fault_evidence_case):
    """Even a populated native intent cannot turn startup failure into success."""
    from taskvalet.swarm_run import RunRefused

    from .linux_native import validate_fault

    case = fault_evidence_case
    case.cleanup["trigger"]["reason"] = "unrelated_startup_failure"
    with pytest.raises(RunRefused):
        validate_fault(
            case.scenario,
            case.cleanup,
            case.snapshot,
            holding=case.holding,
            injection=case.injection,
            uncertain=case.uncertain,
        )


def test_interrupted_reservation_survives_cleanup_without_refund(managed_trial):
    """Independent stopping must retain the full ceiling for an unknown result."""
    from .linux_native import check_accounting

    managed_trial.admit()
    budget = managed_trial.budget
    budget.ledger.reserve(
        "interrupted-native-call", "a_hugin", "a" * 64, clock=budget.clock
    )
    before = budget.ledger.snapshot()
    budget.ledger.fence("Synthetic interruption before usage")
    assert managed_trial.cancel()["complete"]
    after = check_accounting(budget.ledger, "cancel")
    assert after["unsettled_calls"] == 1
    assert after["calls"] == before["calls"]
    assert after["exposure_micro_usd"] == before["exposure_micro_usd"] == 10
    assert budget.ledger.reserve(
        "interrupted-native-call", "a_hugin", "a" * 64, clock=budget.clock
    ).replayed
    assert budget.ledger.snapshot() == after


def test_deadline_controller_waits_for_guardian_before_exit(
    managed_trial, tmp_path, monkeypatch
):
    """A guardian polling just after cutoff must still observe a live controller."""
    from . import linux_native

    managed_trial.admit()
    ledger = managed_trial.budget.ledger
    cutoff = ledger.snapshot()["work_monotonic_deadline"]
    receipt = tmp_path / "guardian-cleanup.json"
    observations = []

    def guardian_poll(predicate, seconds):
        assert seconds > 0
        assert ledger.snapshot()["state"] == "rehearsing"
        observations.append("controller_alive_at_guardian_poll")
        receipt.write_text('{"trigger":{"reason":"work_deadline"}}')
        assert predicate()

    monkeypatch.setattr(linux_native, "wait_for", guardian_poll)
    linux_native.finish_controller(
        ledger, tmp_path, "deadline", now=cutoff + 0.001
    )
    assert observations == ["controller_alive_at_guardian_poll"]


def test_interface_probe_works_when_netlink_is_denied(
    kernel_net_dev, monkeypatch
):
    """Interface enumeration must preserve the AF_UNIX/AF_INET-only policy."""
    import socket

    from .linux_native import kernel_interface_names

    monkeypatch.setattr(
        socket,
        "if_nameindex",
        lambda: (_ for _ in ()).throw(OSError(97, "family denied")),
    )
    assert kernel_interface_names(str(kernel_net_dev)) == {"lo"}
    with kernel_net_dev.open("a") as out:
        out.write("eth0: 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0\n")
    assert kernel_interface_names(str(kernel_net_dev)) == {"lo", "eth0"}


def test_five_fake_providers_stop_within_guardian_grace():
    """A sequential five-provider shutdown must fit the original stop budget."""
    from contextlib import ExitStack

    from .fake_provider import FakeProvider

    stack = ExitStack()
    try:
        for _ in range(5):
            stack.enter_context(FakeProvider())
    finally:
        started = time.monotonic()
        stack.close()
    assert time.monotonic() - started < 1.5


def test_native_diagnostics_omit_exception_payloads(capsys):
    """Keep useful failure locations without printing messages or frame locals."""
    import sys

    from .linux_native import NATIVE_DIAGNOSTIC_SETUP

    previous = sys.gettrace()
    scope = {}
    try:
        exec(NATIVE_DIAGNOSTIC_SETUP, scope)
        compiled = compile(
            "def main():\n raise RuntimeError('private-fixture-marker')\nmain()",
            "/opt/site/taskvalet/swarm_host/native_runtime.py",
            "exec",
        )
        with pytest.raises(RuntimeError):
            exec(compiled, scope)
    finally:
        sys.settrace(previous)
    error = capsys.readouterr().err
    assert "RuntimeError" in error and "main" in error
    assert "private-fixture-marker" not in error


def test_readiness_checks_stop_before_native_dispatch(linux_preparation_case):
    """Credential/tool readiness must not execute a native member or publish work."""
    case = linux_preparation_case
    result = case.owner.member("a_hugin", readiness_only=True)
    assert result["readiness_only"] is True
    assert [label.split("-", 1)[0] for label in case.starts] == [
        "front",
        "probe",
    ]
    assert case.owner.budget.ledger.snapshot()["calls"] == 0
    assert not case.owner.trial.findings


@pytest.mark.parametrize("kind", ["run", "controller"])
def test_readiness_cli_routes_without_starting_services(
    kind, monkeypatch, capsys
):
    """Both operator and controller parsers must accept the preparation-only mode."""
    import sys

    from . import linux_native

    calls = []
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "linux_native",
            kind,
            "/var/lib/task004-native-five-fixture/readiness",
            "/var/lib/fixture/prepared.json",
            "readiness",
        ],
    )

    def run(root, prepared, scenario):
        calls.append((kind, scenario))
        return {"units": 0, "cleanup": {"complete": True}}

    monkeypatch.setattr(linux_native, "rehearse", run)
    monkeypatch.setattr(linux_native, "controller", run)
    linux_native.main()
    assert calls == [(kind, "readiness")]


def test_deadline_model_repeats_read_only_work_on_its_exact_claim(
    remote_trial_case, managed_trial
):
    """The native model must remain busy without completing or creating jobs."""
    trial = managed_trial.trial
    role = "a_hugin"
    remote_trial_case.config.update(
        scenario="deadline",
        spec=managed_trial.budget.spec.model_dump(mode="json"),
    )
    for _ in range(3):
        name, arguments = remote_trial_case.next_step(role)
        assert name == "taskvalet_knowledge"
        assert arguments == {"task": trial.tasks[role]}
        result = trial.members[role].invoke_result(name, arguments)
        assert not result["is_error"]
    assert trial.fixture.synthetic_jobs == 0
    assert not trial.findings
    assert (
        trial.fixture.service.detail(trial.fixture.project, trial.tasks[role])[
            "stage"
        ]
        != "review"
    )


def test_shared_deadline_reaches_review_before_existing_native_idle_hold(
    shared_deadline_trial, managed_trial
):
    """Shared deadline planning finishes bounded work before its OS-process hold."""
    trial = managed_trial.trial
    role = "a_hugin"
    bindings = dict(trial.bindings)
    actions = []
    for _ in range(5):
        step = shared_deadline_trial.next_step(role)
        if step is None:
            break
        name, arguments = step
        actions.append(name)
        result = trial.members[role].invoke_result(name, arguments)
        assert not result["is_error"], result
    assert actions == [
        "taskvalet_compute_submit",
        "taskvalet_lemma_export",
        "taskvalet_lemma_publish",
        "taskvalet_result",
    ]
    assert trial.fixture.synthetic_jobs == 1
    assert (
        trial.fixture.service.detail(trial.fixture.project, trial.tasks[role])[
            "stage"
        ]
        == "review"
    )
    assert trial.bindings == bindings


@pytest.mark.parametrize("fault_evidence_case", ["deadline"], indirect=True)
def test_deadline_during_startup_cannot_count_as_active_model_stop(
    fault_evidence_case,
):
    """A true cutoff receipt alone cannot establish an in-flight model test."""
    from taskvalet.swarm_run import RunRefused

    from .linux_native import validate_fault

    case = fault_evidence_case
    case.snapshot["calls"] = 0
    with pytest.raises(RunRefused):
        validate_fault(
            "deadline", case.cleanup, case.snapshot, holding=case.holding
        )
