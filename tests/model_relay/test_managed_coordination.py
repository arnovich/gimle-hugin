"""Native workflow conformance through existing managed host controls."""

import os
import sys
from contextlib import contextmanager
from uuid import uuid4

import pytest

pytest.importorskip("taskvalet")
from taskvalet.swarm_run import RunRefused  # noqa: E402


def test_prepare_is_read_only_until_rehearsal_admission(managed_trial):
    """Preparation and status preserve the same lifetime without tool authority."""
    managed = managed_trial
    before = managed.status()
    assert before["state"] == "prepared" and before["calls"] == 0
    assert managed.prepare().snapshot() == before
    with pytest.raises(RunRefused):
        managed.provider("a_hugin").definitions()
    assert managed.status() == before
    assert managed.trial.fixture.synthetic_jobs == 0


def test_changed_spec_cannot_replace_the_prepared_lifetime(managed_trial):
    """The canonical run ID cannot acquire a fresh budget under another spec."""
    managed = managed_trial
    before = managed.status()
    changed = managed.budget.spec.model_copy(update={"budget_micro_usd": 301})
    with pytest.raises(RunRefused):
        managed.budget.host.prepare(changed)
    assert managed.status() == before


@pytest.mark.parametrize("drift", ["changed", "missing"])
def test_reconstruction_cannot_heal_prepared_artifact(managed_trial, drift):
    """Reopening a prepared lifetime must preserve, not rewrite, its artifact pin."""
    from .managed_coordination import ManagedCoordination

    managed = managed_trial
    before = managed.status()
    if drift == "changed":
        managed.canary.write_text("Changed artifact")
    else:
        managed.canary.unlink()
    reopened = ManagedCoordination(managed.trial)
    with pytest.raises(RunRefused):
        reopened.admit()
    assert reopened.status() == before
    if drift == "changed":
        assert managed.canary.read_text() == "Changed artifact"
    else:
        assert not managed.canary.exists()


@pytest.mark.parametrize("drift", ["artifact", "claim"])
def test_drift_prevents_admission_and_dispatch(managed_trial, drift):
    """Changed prepared inputs or released actors cannot reach accounting admission."""
    managed = managed_trial
    if drift == "artifact":
        managed.canary.write_text("changed prepared artifact")
    else:
        f = managed.trial.fixture
        f.post(
            f.owner,
            "/commands",
            {
                "action": "release",
                "task": managed.trial.tasks["a_hugin"],
                "text": "Offline admission drift regression.",
                "revision": f.store.snapshot().revision,
                "request_id": str(uuid4()),
            },
        )
    with pytest.raises(RunRefused):
        managed.admit()
    assert managed.status()["state"] == "prepared"
    assert managed.status()["calls"] == 0
    assert not managed.resources


def test_managed_receipt_replay_never_resubmits_job(managed_trial):
    """The broker's durable receipt returns the exact job without another submission."""
    managed = managed_trial
    managed.admit()
    role = "a_hugin"
    body = {
        "name": "taskvalet_compute_submit",
        "arguments": {
            "task": managed.trial.tasks[role],
            "source": managed.trial.sources[role],
        },
    }
    identity = str(uuid4())
    first = managed.dispatch(role, identity, body)
    second = managed.dispatch(role, identity, body)
    assert first == second and not first["is_error"]
    assert len(managed.inventory.resources("job")) == 1
    cleanup = managed.cancel()
    assert cleanup["complete"]
    assert cleanup["jobs"] == [first["content"]["id"]]
    assert managed.status()["state"] == "cancelled"


def test_incomplete_cleanup_is_not_reported_as_success(managed_trial):
    """A missing owned-resource handle stays incomplete rather than broadening stop."""
    managed = managed_trial
    managed.admit()
    identity = managed.inventory.prefix + "unconfirmed.service"
    managed.inventory.unit(identity, {"fixture_resource": "unconfirmed"})
    result = managed.cancel()
    assert not result["complete"]
    assert result["errors"][0]["resource"] == identity
    assert managed.status()["state"] == "cancelled"


def test_changed_replay_and_foreign_member_are_refused(managed_trial):
    """Receipt identity cannot authorize another payload or another actor."""
    managed = managed_trial
    managed.admit()
    body = {
        "name": "taskvalet_assignment",
        "arguments": {"task": managed.trial.tasks["a_hugin"]},
    }
    identity = str(uuid4())
    first = managed.dispatch("a_hugin", identity, body)
    assert managed.dispatch("a_hugin", identity, body) == first
    with pytest.raises(RunRefused):
        managed.dispatch("a_hugin", identity, {**body, "name": "changed"})
    with pytest.raises(RunRefused):
        managed.dispatch("b_coding", identity, body)
    with pytest.raises(RunRefused):
        managed.broker.dispatch(
            "a_hugin", "wrong-token", "invoke", str(uuid4()), body
        )


def test_persistent_tool_limit_survives_broker_reconstruction(managed_trial):
    """Restarting the broker cannot reset native tool counters."""
    from taskvalet.swarm_host.broker import MemberBroker

    managed = managed_trial
    managed.admit()
    body = {"name": "unknown", "arguments": {}}
    for _ in range(16):
        assert managed.dispatch("a_hugin", str(uuid4()), body)["is_error"]
    broker = MemberBroker(
        managed.budget.ledger, managed.budget.tokens, clock=managed.budget.clock
    )
    broker.attach(
        "a_hugin",
        managed.trial.participants["a_hugin"],
        managed.trial.fixture.binding,
    )
    with pytest.raises(RunRefused):
        broker.dispatch(
            "a_hugin",
            managed.budget.tokens["a_hugin"],
            "invoke",
            str(uuid4()),
            body,
        )
    assert not managed.inventory.resources("job")


def test_native_commit_rechecks_claim_after_admission(managed_trial):
    """Admission does not substitute for the server's atomic assignment guard."""
    managed = managed_trial
    managed.admit()
    f = managed.trial.fixture
    f.post(
        f.owner,
        "/commands",
        {
            "action": "release",
            "task": managed.trial.tasks["a_hugin"],
            "text": "Offline commit drift regression.",
            "revision": f.store.snapshot().revision,
            "request_id": str(uuid4()),
        },
    )
    result = managed.dispatch(
        "a_hugin",
        str(uuid4()),
        {
            "name": "taskvalet_compute_submit",
            "arguments": {
                "task": managed.trial.tasks["a_hugin"],
                "source": managed.trial.sources["a_hugin"],
            },
        },
    )
    assert result["is_error"]
    assert not managed.inventory.resources("job")
    assert f.synthetic_jobs == 0


def test_persistent_submission_limit_fences_third_job(managed_trial):
    """The broker inventories at most two submissions for the original actor."""
    managed = managed_trial
    managed.admit()
    body = {
        "name": "taskvalet_compute_submit",
        "arguments": {
            "task": managed.trial.tasks["a_hugin"],
            "source": managed.trial.sources["a_hugin"],
        },
    }
    jobs = [managed.dispatch("a_hugin", str(uuid4()), body) for _ in range(2)]
    assert all(not job["is_error"] for job in jobs)
    with pytest.raises(RunRefused):
        managed.dispatch("a_hugin", str(uuid4()), body)
    assert len(managed.inventory.resources("job")) == 2
    assert managed.cancel()["complete"]


def test_expired_lifetime_cannot_start_resource_or_tool(managed_trial):
    """The same original work deadline gates dispatch and resource admission."""
    from taskvalet.swarm_run import ClockReading

    managed = managed_trial
    managed.admit()
    before = managed.status()
    at = managed.budget.clock()

    def expired():
        return ClockReading(at.boot, at.monotonic + 301, at.wall + 301)

    managed.budget.clock = managed.broker.clock = expired
    with pytest.raises(RunRefused):
        managed.provider("a_hugin").definitions()
    with pytest.raises(RunRefused):
        with managed.own(
            "expired", lambda: pytest.fail("Started after deadline")
        ):
            pass
    assert not managed.resources
    assert (
        managed.status()["work_monotonic_deadline"]
        == before["work_monotonic_deadline"]
    )


def test_uncertain_model_recovery_keeps_exposure_and_deadlines(managed_trial):
    """Recovery fences the original ledger without refund, restart or readmission."""
    managed = managed_trial
    managed.admit()
    managed.budget.ledger.reserve(
        "uncertain", "a_hugin", "a" * 64, clock=managed.budget.clock
    )
    before = managed.status()
    after = managed.budget.host.resume(managed.budget.spec.run_id)
    assert after["state"] == "fenced" and after["unsettled_calls"] == 1
    for key in (
        "calls",
        "exposure_micro_usd",
        "work_monotonic_deadline",
        "cleanup_wall_deadline",
    ):
        assert after[key] == before[key]
    assert managed.prepare().snapshot() == after
    with pytest.raises(RunRefused):
        managed.admit()
    with pytest.raises(RunRefused):
        managed.provider("a_hugin").definitions()
    assert not managed.resources


def test_unconfirmed_tool_receipt_never_repeats(managed_trial):
    """A durable unfinished native exchange is not silently retried."""
    managed = managed_trial
    managed.admit()
    identity = str(uuid4())
    body = {
        "name": "taskvalet_compute_submit",
        "arguments": {
            "task": managed.trial.tasks["a_hugin"],
            "source": managed.trial.sources["a_hugin"],
        },
    }
    managed.inventory.begin_tool(identity, "a_hugin", body)
    with pytest.raises(RunRefused):
        managed.dispatch("a_hugin", identity, body)
    assert not managed.inventory.resources("job")


def test_owned_resource_intent_precedes_start_and_cannot_restart(managed_trial):
    """Cleanup uses the exact registered handle and never starts it twice."""
    managed = managed_trial
    managed.admit()
    events = []

    @contextmanager
    def resource():
        assert len(managed.resources) == 1
        events.append("started")
        try:
            yield "fixture"
        finally:
            events.append("stopped")

    with managed.own("exact-resource", resource) as value:
        assert value == "fixture"
        assert managed.cancel()["complete"]
    assert events == ["started", "stopped"]
    with pytest.raises(RunRefused):
        with managed.own("exact-resource", resource):
            pytest.fail("Cancelled resource restarted")


def test_cleanup_attempts_remaining_resources_after_failure(managed_trial):
    """An unconfirmed start cannot hide successful stopping of other ownership."""
    managed = managed_trial
    managed.admit()

    @contextmanager
    def fails():
        raise RuntimeError("Synthetic context start failed")
        yield  # pragma: no cover

    with pytest.raises(RuntimeError):
        with managed.own("failed-start", fails):
            pass
    identity = managed.inventory.prefix + "confirmed.service"
    from contextlib import ExitStack

    managed.inventory.unit(identity, {"fixture_resource": "confirmed"})
    managed._handles[identity] = ExitStack()
    result = managed.cancel()
    assert not result["complete"]
    assert identity in result["stopped_units"]
    assert result["errors"][0]["resource"].endswith("-failed-start.service")


def test_failed_teardown_cannot_become_success_on_repeat(managed_trial):
    """An exhausted ExitStack is not a stop receipt after its callback failed."""
    from contextlib import ExitStack

    managed = managed_trial
    managed.admit()
    identity = managed.inventory.prefix + "bad-stop.service"
    managed.inventory.unit(identity, {"fixture_resource": "bad-stop"})
    stack = ExitStack()

    def fails():
        raise RuntimeError("Synthetic teardown failed")

    stack.callback(fails)
    managed._handles[identity] = stack
    assert not managed.cancel()["complete"]
    assert not managed.cancel()["complete"]


def test_owned_child_is_stopped_without_adopting_an_external_pid(managed_trial):
    """Only a separately grouped child created after ownership intent is stopped."""
    managed = managed_trial
    managed.admit()
    with pytest.raises(RunRefused):
        managed.launch([sys.executable, "-I", "-c", "pass"])
    assert not managed.resources
    child = managed.launch(
        [sys.executable, "-I", "-c", "import time; time.sleep(60)"],
        start_new_session=True,
    )
    assert child.poll() is None
    assert managed.cancel()["complete"]
    assert child.poll() is not None


def test_exited_leader_does_not_confirm_descendant_cleanup(
    managed_trial, tmp_path
):
    """An exited owned leader with a live group remains incomplete without adoption."""
    import signal

    managed = managed_trial
    managed.admit()
    marker = tmp_path / "descendant-ready"
    source = (
        "import subprocess,sys,pathlib; "
        "child=subprocess.Popen([sys.executable,'-I','-c','import time; time.sleep(30)']); "
        "pathlib.Path(sys.argv[1]).write_text(str(child.pid))"
    )
    leader = managed.launch(
        [sys.executable, "-I", "-c", source, str(marker)],
        start_new_session=True,
    )
    try:
        leader.wait(timeout=5)
        assert marker.exists()
        result = managed.cancel()
        assert not result["complete"]
        assert result["errors"][0]["resource"].endswith(".service")
    finally:
        # Test-only disposal of the deliberately created descendant. The managed
        # backend has correctly refused to adopt/kill a group after leader exit.
        os.killpg(leader.pid, signal.SIGKILL)


@pytest.mark.skipif(
    sys.platform != "darwin"
    or os.environ.get("TASK004_NATIVE_TRANSPORT") != "1",
    reason="Explicit pinned native runtime opt-in required",
)
def test_managed_native_workflow(managed_trial, tmp_path):
    """The real native workflow uses persistent broker limits and owned cleanup."""
    from .coordination_native import run_native_trial

    report = run_native_trial(
        managed_trial.trial, tmp_path / "native", management=managed_trial
    )
    assert report["managed_cleanup"]["complete"]
    assert len(report["managed_cleanup"]["jobs"]) == 2
    assert report["ledger"]["state"] == "cancelled"
    assert report["selected_only"] and report["owner_queue_unchanged"]
