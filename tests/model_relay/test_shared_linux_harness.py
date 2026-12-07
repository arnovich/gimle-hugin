"""The Linux driver attaches once to the original shared run, never another run."""

import copy

import pytest

pytest.importorskip("taskvalet")


def test_shared_driver_adopts_only_empty_prepared_private_relay(tmp_path):
    """The host prepares namespace mountpoints before the controller can execute."""
    from taskvalet.swarm_run import RunRefused

    from .linux_native import prepare_relay_directory

    relay = tmp_path / "relay"
    relay.mkdir(mode=0o700)
    prepare_relay_directory(relay, shared=True)
    assert not list(relay.iterdir())
    (relay / "old-socket-marker").write_text("preserve")
    with pytest.raises(RunRefused, match="empty"):
        prepare_relay_directory(relay, shared=True)


@pytest.mark.parametrize("kind", ["symlink", "public", "standalone"])
def test_driver_cannot_adopt_foreign_or_standalone_relay(tmp_path, kind):
    """Precreation never authorizes an old controller restart or repairs permissions."""
    from taskvalet.swarm_run import RunRefused

    from .linux_native import prepare_relay_directory

    relay = tmp_path / "relay"
    if kind == "symlink":
        relay.symlink_to(tmp_path / "outside")
    else:
        relay.mkdir(mode=0o755 if kind == "public" else 0o700)
        if kind == "public":
            relay.chmod(0o755)
    with pytest.raises((RunRefused, FileExistsError)):
        prepare_relay_directory(relay, shared=kind != "standalone")


def test_shared_attachment_keeps_original_lifetime(
    managed_trial, shared_driver_context
):
    """The attachment checks admission without creating another ledger or claim."""
    from .shared_linux import SharedLinuxRun

    managed = managed_trial
    managed.budget.host.submit(managed.budget.spec.run_id, rehearsal=True)
    before = managed.status()
    run = SharedLinuxRun(shared_driver_context, managed.budget)
    assert run.ledger.specification() == managed.budget.spec
    assert managed.status() == before
    assert len(run.units) == 13


def test_shared_attachment_cannot_admit(managed_trial, shared_driver_context):
    """A context and file paths alone cannot begin the original prepared lifetime."""
    from taskvalet.swarm_run import RunRefused

    from .shared_linux import SharedLinuxRun

    with pytest.raises(RunRefused):
        SharedLinuxRun(shared_driver_context, managed_trial.budget)
    assert managed_trial.status()["state"] == "prepared"


def test_extra_probe_unit_refuses_attachment(
    managed_trial, shared_driver_context
):
    """Unknown helper services cannot hide outside the thirteen-service catalog."""
    from taskvalet.swarm_host.inventory import Inventory
    from taskvalet.swarm_run import RunRefused

    from .shared_linux import SharedLinuxRun

    budget = managed_trial.budget
    budget.host.submit(budget.spec.run_id, rehearsal=True)
    Inventory(budget.ledger).unit(
        "tv-swarm-" + budget.spec.digest[:20] + "-probe-test.service", {}
    )
    with pytest.raises(RunRefused, match="inventory"):
        SharedLinuxRun(shared_driver_context, budget)


def test_shared_clock_refuses_earlier_cutoff(
    managed_trial, shared_driver_context, monkeypatch
):
    """The shared API cutoff clips work without changing original persisted clocks."""
    from taskvalet.swarm_host.inventory import digest
    from taskvalet.swarm_run import ClockReading, RunRefused

    from .shared_linux import SharedLinuxRun

    budget = managed_trial.budget
    budget.host.submit(budget.spec.run_id, rehearsal=True)
    context = copy.deepcopy(shared_driver_context)
    at = budget.clock()
    context["work_monotonic_deadline"] = at.monotonic + 1
    context["work_wall_deadline"] = at.wall + 1
    context["sha256"] = digest(
        {k: v for k, v in context.items() if k != "sha256"}
    )
    run = SharedLinuxRun(context, budget)
    original = budget.ledger.snapshot()
    monkeypatch.setattr(
        run,
        "_clock",
        lambda: ClockReading(at.boot, at.monotonic + 2, at.wall + 2),
    )
    with pytest.raises(RunRefused):
        run.work_clock()
    assert budget.ledger.snapshot() == original


def test_shared_label_cannot_start_helper(managed_trial, shared_driver_context):
    """The start wrapper refuses before it can call the systemd backend."""
    from types import SimpleNamespace

    from taskvalet.swarm_run import RunRefused

    from .shared_linux import SharedLinuxRun

    budget = managed_trial.budget
    budget.host.submit(budget.spec.run_id, rehearsal=True)
    run = SharedLinuxRun(shared_driver_context, budget)
    host = SimpleNamespace(
        start=lambda *a, **k: pytest.fail("unregistered service dispatched")
    )
    with pytest.raises(RunRefused, match="catalog"):
        run.start(host, "probe-test", [], [], seconds=30)


def test_original_fixture_survives_private_controller_handoff(
    managed_trial, shared_driver_context
):
    """Reopen the same five journals without enrollment, owner keys or new claims."""
    from .shared_linux import export_attachment, restore_attachment

    managed = managed_trial
    path = (
        __import__("pathlib").Path(shared_driver_context["directory"])
        / "attachment.json"
    )
    expected = export_attachment(managed.trial, managed.budget, None, path)
    before = managed.trial.fixture.store.snapshot().revision
    actors = {
        r: p.identity["actor"] for r, p in managed.trial.participants.items()
    }
    managed.budget.host.submit(managed.budget.spec.run_id, rehearsal=True)
    trial, budget, prepared = restore_attachment(
        shared_driver_context, path, expected, clock=managed.budget.clock
    )
    try:
        assert prepared is None
        assert {
            r: p.identity["actor"] for r, p in trial.participants.items()
        } == actors
        assert trial.bindings == managed.trial.bindings
        assert budget.spec == managed.budget.spec
        assert budget.ledger.snapshot() == managed.budget.ledger.snapshot()
        assert trial.fixture.store.snapshot().revision == before
        assert path.stat().st_mode & 0o077 == 0
    finally:
        trial.stack.close()


@pytest.mark.parametrize("native_hugin", [False, True])
def test_restored_fixture_publishes_and_requests_review(
    managed_trial,
    shared_driver_context,
    hugin_environment,
    monkeypatch,
    native_hugin,
):
    """A fork must retain registered writers, not merely authenticated claims."""
    from pathlib import Path

    from taskvalet.auth import Credentials

    from .shared_linux import export_attachment, restore_attachment

    c = managed_trial
    path = Path(shared_driver_context["directory"]) / "attachment.json"
    pin = export_attachment(c.trial, c.budget, None, path)
    c.budget.host.submit(c.budget.spec.run_id, rehearsal=True)
    before = c.budget.ledger.snapshot()
    monkeypatch.setattr(
        Credentials,
        "issue",
        lambda *args, **kwargs: pytest.fail("No replacement credentials"),
    )
    trial, budget, _ = restore_attachment(
        shared_driver_context, path, pin, clock=c.budget.clock
    )
    try:
        for role in trial.roles:
            if native_hugin and role == "a_hugin":
                import time

                from gimle.hugin.integrations.bounded_member import (
                    run_taskvalet_member,
                )

                def completion(**kwargs):
                    name, arguments = trial.next_step(role)
                    return {
                        "role": "assistant",
                        "content": arguments,
                        "tool_call": name,
                        "tool_call_id": "call-"
                        + str(len(trial.members[role].calls)),
                    }

                result = run_taskvalet_member(
                    trial.members[role],
                    environment=hugin_environment,
                    completion=completion,
                    model="synthetic-only",
                    instructions="Use the scoped synthetic tools.",
                    task=trial.tasks[role],
                    max_llm_calls=12,
                    deadline=time.monotonic() + 30,
                )
                assert result["review_observed"] and result["calls"] == 4
                continue
            while step := trial.next_step(role):
                name, arguments = step
                result = trial.members[role].invoke_result(name, arguments)
                assert result["is_error"] is False, (role, name, result)
        report = trial.report()
        assert report["selected_only"] and report["cross_team_reuse"]
        assert report["owner_queue_unchanged"]
        assert trial.bindings == c.trial.bindings
        assert budget.ledger.snapshot() == before
        assert len(trial.fixture.service.runs.list()) == 5
    finally:
        trial.stack.close()


def test_missing_worker_registration_causes_publication_and_review_refusals(
    coordination_trial,
):
    """The saved 403 then 409 follow from losing the registered worker context."""
    from taskvalet.runs import RunRegistry

    trial = coordination_trial
    original = trial.fixture.service.runs
    trial.fixture.service.runs = RunRegistry()
    try:
        outcomes = []
        for _ in range(4):
            name, arguments = trial.next_step("a_hugin")
            outcomes.append(
                trial.members["a_hugin"].invoke_result(name, arguments)
            )
        assert all(not outcome["is_error"] for outcome in outcomes[:2])
        assert [outcome["content"]["status"] for outcome in outcomes[2:]] == [
            403,
            409,
        ]
        assert (
            trial.fixture.service.detail(
                trial.fixture.project, trial.tasks["a_hugin"]
            )["stage"]
            == "ongoing"
        )
    finally:
        trial.fixture.service.runs.close()
        trial.fixture.service.runs = original


def test_restoration_refuses_pending_work_before_resuming(
    managed_trial, shared_driver_context
):
    """An unused attachment cannot replay an unresolved mutation automatically."""
    import json
    from pathlib import Path

    from taskvalet.swarm_run import RunRefused

    from .shared_linux import export_attachment, restore_attachment

    c = managed_trial
    path = Path(shared_driver_context["directory"]) / "attachment.json"
    pin = export_attachment(c.trial, c.budget, None, path)
    c.budget.host.submit(c.budget.spec.run_id, rehearsal=True)
    journal = c.trial.participants["a_hugin"]._path
    state = json.loads(journal.read_text())
    state["pending"] = {"unconfirmed": "preserve"}
    journal.write_text(json.dumps(state))
    before = c.trial.fixture.store.snapshot().revision
    with pytest.raises(RunRefused, match="pending work"):
        restore_attachment(
            shared_driver_context, path, pin, clock=c.budget.clock
        )
    assert json.loads(journal.read_text())["pending"] == state["pending"]
    assert c.trial.fixture.store.snapshot().revision == before


def test_attachment_never_replays_work_added_after_assignment_validation(
    managed_trial, shared_driver_context, monkeypatch
):
    """Registration cannot turn a concurrent pending finding into an unmetered write."""
    import json
    from pathlib import Path
    from uuid import uuid4

    from fastapi.testclient import TestClient
    from taskvalet.participation import Participant
    from taskvalet.swarm_run import RunRefused

    from .shared_linux import export_attachment, restore_attachment

    c = managed_trial
    path = Path(shared_driver_context["directory"]) / "attachment.json"
    pin = export_attachment(c.trial, c.budget, None, path)
    c.budget.host.submit(c.budget.spec.run_id, rehearsal=True)
    original_call, original_post = Participant.call, TestClient.post
    injected, posts = [], []
    binding = c.trial.bindings["a_hugin"]
    before = c.trial.fixture.store.snapshot().revision

    def call(self, operation, arguments=None, **kwargs):
        result = original_call(self, operation, arguments, **kwargs)
        if operation == "assignment" and arguments["task"] == binding.task:
            state = json.loads(self._path.read_text())
            state["pending"] = {
                "path": c.trial.fixture.prefix + "/research/commands",
                "payload": {
                    "action": "research_finding",
                    "request_id": str(uuid4()),
                    "revision": before,
                    "problem": binding.problem,
                    "problem_version": binding.problem_version,
                    "assignment": binding.assignment,
                    "kind": "conjecture",
                    "text": "Concurrent pending write must remain untouched.",
                },
            }
            self._path.write_text(json.dumps(state))
            injected.append(state["pending"])
        return result

    def post(self, url, **kwargs):
        posts.append(str(url))
        return original_post(self, url, **kwargs)

    monkeypatch.setattr(Participant, "call", call)
    monkeypatch.setattr(TestClient, "post", post)
    with pytest.raises(RunRefused, match="pending work"):
        restore_attachment(
            shared_driver_context, path, pin, clock=c.budget.clock
        )
    assert len(injected) == 1 and posts == []
    journal = c.trial.participants["a_hugin"]._path
    assert json.loads(journal.read_text())["pending"] == injected[0]
    assert c.trial.fixture.store.snapshot().revision == before


def test_private_handoff_requires_independent_pin(
    managed_trial, shared_driver_context
):
    """A different private checkpoint cannot be selected by an API or model field."""
    from pathlib import Path

    from taskvalet.swarm_run import RunRefused

    from .shared_linux import export_attachment, restore_attachment

    path = Path(shared_driver_context["directory"]) / "attachment.json"
    export_attachment(managed_trial.trial, managed_trial.budget, None, path)
    managed_trial.budget.host.submit(
        managed_trial.budget.spec.run_id, rehearsal=True
    )
    with pytest.raises(RunRefused, match="pinned driver"):
        restore_attachment(
            shared_driver_context,
            path,
            "0" * 64,
            clock=managed_trial.budget.clock,
        )


def test_five_member_linux_path_uses_exact_shared_inventory(shared_linux_case):
    """The real broker handoff uses only guardian, relay and five native pairs."""
    from taskvalet.swarm_host.inventory import Inventory

    from .linux_native import LinuxNativeController

    c = shared_linux_case
    c.budget.host.submit(c.budget.spec.run_id, rehearsal=True)
    before = c.budget.ledger.snapshot()
    inventory = Inventory(c.budget.ledger)
    inventory.unit(
        inventory.prefix + "controller.service", {"fixture_controller": True}
    )
    owner = LinuxNativeController(
        c.trial,
        c.prepared,
        "normal",
        shared_context=c.context,
        original_budget=c.budget,
    )
    c.owner.append(owner)
    report = owner.run()
    assert (
        report["selected_only"]
        and report["owner_queue_unchanged"]
        and report["cross_team_reuse"]
    )
    units = {r["id"] for r in inventory.resources("unit")}
    assert units == set(c.catalog.unit_slots().values())
    assert len(units) == 13
    assert not any(label.startswith("probe-") for label, *_ in c.starts)
    assert c.budget.ledger.snapshot() == before
    assert len(inventory.resources("job")) == 2
    for label, arguments, _, seconds in c.starts:
        if label.startswith("native-"):
            assert (
                "loopback_only" in arguments[-1]
                and "runpy.run_module" in arguments[-1]
            )
        if label != "guardian":
            assert 0 < seconds <= c.budget.spec.work_seconds


def test_changed_shared_policy_refuses_before_service_start(shared_linux_case):
    """A different native policy is not substituted at driver attachment."""
    import json

    from taskvalet.swarm_run import RunRefused

    from .linux_native import LinuxNativeController

    c = shared_linux_case
    c.budget.host.submit(c.budget.spec.run_id, rehearsal=True)
    path = c.services / "service-pairs.json"
    records = json.loads(path.read_text())
    records[0]["paths"]["relay"] = "/var/lib/foreign-relay"
    path.write_text(json.dumps(records))
    with pytest.raises(RunRefused, match="paths"):
        LinuxNativeController(
            c.trial,
            c.prepared,
            "normal",
            shared_context=c.context,
            original_budget=c.budget,
        )
    assert not c.starts


def test_shared_clock_is_safe_inside_a_reservation_transaction(
    managed_trial, shared_driver_context
):
    """The relay clock callback cannot reenter SQLite and deadlock a reservation."""
    from .shared_linux import SharedLinuxRun

    budget = managed_trial.budget
    budget.host.submit(budget.spec.run_id, rehearsal=True)
    run = SharedLinuxRun(shared_driver_context, budget)
    budget.ledger.reserve(
        "bounded-clock", "a_hugin", "a" * 64, clock=run.work_clock
    )
    assert budget.ledger.snapshot()["unsettled_calls"] == 1


def test_empty_fixture_database_is_never_reseeded(
    managed_trial, shared_driver_context
):
    """A lost task database is a stop condition, not another fixture installation."""
    from pathlib import Path

    from taskvalet.swarm_run import RunRefused

    from .shared_linux import export_attachment, restore_attachment

    c = managed_trial
    path = Path(shared_driver_context["directory"]) / "attachment.json"
    pin = export_attachment(c.trial, c.budget, None, path)
    c.budget.host.submit(c.budget.spec.run_id, rehearsal=True)
    # The fixture SQL handles are normally closed between each request.
    database = c.trial.root / "tasks.sqlite3"
    database.write_bytes(b"")
    with pytest.raises(RunRefused, match="database"):
        restore_attachment(
            shared_driver_context, path, pin, clock=c.budget.clock
        )
    assert database.stat().st_size == 0


def test_independent_shared_guardian_writes_execution_receipt(
    shared_guardian_case,
):
    """The receipt is produced after controller exit without stopping the guardian."""
    import json

    from .shared_linux import shared_guardian

    c = shared_guardian_case
    shared_guardian(c.config)
    result = json.loads((c.directory / "driver-result.json").read_text())
    assert result["state"] == "complete" and result["cleanup"]["jobs"] == [
        c.job
    ]
    assert result["context_sha256"] == c.config["shared_context"]["sha256"]
    assert result["artifacts"][0]["name"] == "linux-summary.json"
    assert not any(
        e[0] == "stop" and e[1].endswith("-guardian.service") for e in c.events
    )


def test_missing_job_database_keeps_cleanup_unconfirmed(shared_guardian_case):
    """Missing native job state must not be recreated and reported as absent work."""
    import json

    from .shared_linux import shared_guardian

    c = shared_guardian_case
    c.compute_db.unlink()
    shared_guardian(c.config)
    result = json.loads((c.directory / "driver-result.json").read_text())
    assert result["state"] == "failed" and not result["cleanup"]["complete"]
    assert not c.compute_db.exists()
    assert not any(e[0] == "cancel" for e in c.events)


@pytest.mark.parametrize(
    "shared_guardian_case", ["real-zero-job"], indirect=True
)
def test_zero_job_cancel_hands_receipt_from_guardian_to_supervisor(
    shared_guardian_case,
):
    """Use actual shared cleanup and publication; simulate only kernel signals."""
    import time
    from pathlib import Path
    from types import SimpleNamespace

    from taskvalet.mixed_runner import verify_driver_context
    from taskvalet.mixed_systemd import MixedSystemdHost
    from taskvalet.pool_models import MixedPoolProfile
    from taskvalet.swarm_host.linux import host_clock
    from taskvalet.swarm_host.notebook_profile import save_private

    from .shared_linux import shared_guardian

    c = shared_guardian_case
    context = c.config["shared_context"]
    origin = verify_driver_context(context)
    catalog = MixedPoolProfile.model_validate(
        {k: v for k, v in context["catalog"].items() if k != "sha256"}
    )
    save_private(c.directory / "driver-context.json", context)
    execution = SimpleNamespace(
        origin=origin,
        directory=c.directory,
        catalog=catalog,
        state={
            "id": context["execution_id"],
            "profile": context["catalog"],
            "launch_intent": True,
        },
        cleanup_clock=host_clock,
    )
    backend = MixedSystemdHost(execution)
    at = host_clock()
    bound = {
        "monotonic": at.monotonic + 5,
        "wall": at.wall + 5,
        "ceiling_monotonic": time.monotonic() + 5,
        "ceiling_wall": time.time() + 5,
    }
    before = c.ledger.snapshot()
    guardian = "tv-swarm-" + origin.spec.digest[:20] + "-guardian.service"
    first = backend.stop(bound)
    assert not first["jobs_stopped"]
    assert ("stop", guardian) not in c.events
    shared_guardian(c.config)
    assert ("stop", guardian) not in c.events
    assert Path(c.config["receipt"]).exists()
    assert backend._result().cleanup.complete
    final = backend.stop(bound)
    assert final["jobs_stopped"] and final["accounting_reconciled"]
    assert ("stop", guardian) in c.events
    assert all(not u["active"] and u["cgroup_empty"] for u in final["units"])
    after = c.ledger.snapshot()
    assert after["calls"] == before["calls"] == 0
    assert all(after[k] == before[k] for k in before if "deadline" in k)


def test_shared_readiness_has_no_native_calls_or_jobs(shared_linux_case):
    """The inline probes use the same thirteen services without running either model loop."""
    from taskvalet.swarm_host.inventory import Inventory

    from .linux_native import LinuxNativeController

    c = shared_linux_case
    c.budget.host.submit(c.budget.spec.run_id, rehearsal=True)
    inventory = Inventory(c.budget.ledger)
    inventory.unit(inventory.prefix + "controller.service", {})
    owner = LinuxNativeController(
        c.trial,
        c.prepared,
        "readiness",
        shared_context=c.context,
        original_budget=c.budget,
    )
    c.owner.append(owner)
    result = owner.run(readiness_only=True)
    assert result["model_calls"] == 0
    assert not inventory.resources("job")
    assert not any(member.calls for member in c.trial.members.values())
    assert {r["id"] for r in inventory.resources("unit")} == set(
        c.catalog.unit_slots().values()
    )
    assert [label for label, *_ in c.starts][:2] == ["guardian", "relay"]
    assert all(
        "runpy.run_module" not in args[-1]
        for label, args, _, _ in c.starts
        if label.startswith("native-")
    )


def test_repeat_shared_attachment_is_not_a_second_attempt(
    managed_trial, shared_driver_context
):
    """A durable intent prevents a duplicate controller attachment even before calls."""
    from taskvalet.swarm_run import RunRefused

    from .shared_linux import SharedLinuxRun

    budget = managed_trial.budget
    budget.host.submit(budget.spec.run_id, rehearsal=True)
    SharedLinuxRun(shared_driver_context, budget)
    with pytest.raises(RunRefused, match="already been attempted"):
        SharedLinuxRun(shared_driver_context, budget)


def test_shared_service_observation_uses_original_remaining_time(
    managed_trial, shared_driver_context, monkeypatch
):
    """A systemd observation cannot outwait the earlier admitted work cutoff."""
    from types import SimpleNamespace

    from .shared_linux import CatalogHost, SharedLinuxRun

    budget = managed_trial.budget
    budget.host.submit(budget.spec.run_id, rehearsal=True)
    run = SharedLinuxRun(shared_driver_context, budget)
    monkeypatch.setattr(run, "remaining", lambda: 0.125)
    observed = []
    backend = SimpleNamespace(
        properties=lambda *args, **kwargs: observed.append(kwargs) or {}
    )
    CatalogHost(run, backend).properties(next(iter(run.units)), timeout=5)
    assert observed == [{"timeout": 0.125}]


@pytest.mark.parametrize(
    ("database", "statement"),
    [
        ("access.sqlite3", "DELETE FROM workspace"),
        ("tasks.sqlite3", "DELETE FROM projects"),
        ("compute.sqlite3", "DROP TABLE compute_cancelled_intents"),
    ],
)
def test_changed_fixture_state_is_refused_without_repair(
    managed_trial, shared_driver_context, database, statement
):
    """Existing table names cannot conceal lost authority, projects or receipts."""
    import sqlite3
    from pathlib import Path

    from taskvalet.swarm_run import RunRefused

    from .shared_linux import export_attachment, restore_attachment

    c = managed_trial
    path = Path(shared_driver_context["directory"]) / "attachment.json"
    pin = export_attachment(c.trial, c.budget, None, path)
    c.budget.host.submit(c.budget.spec.run_id, rehearsal=True)
    db_path = c.trial.root / database
    with sqlite3.connect(db_path) as db:
        db.execute(statement)
    before = db_path.read_bytes()
    with pytest.raises(RunRefused, match="database"):
        restore_attachment(
            shared_driver_context, path, pin, clock=c.budget.clock
        )
    assert db_path.read_bytes() == before


def test_pinned_readiness_entry_never_runs_native_model_loop(
    shared_linux_case, monkeypatch
):
    """The executable wrapper pins readiness, not just a direct controller test."""
    import json
    import sys
    from pathlib import Path

    from taskvalet.swarm_host import linux

    from . import linux_native
    from .shared_linux import driver_source, export_attachment

    c = shared_linux_case
    directory = Path(c.context["directory"])
    attachment = directory / "attachment.json"
    pin = export_attachment(c.trial, c.budget, c.prepared, attachment)
    c.budget.host.submit(c.budget.spec.run_id, rehearsal=True)
    context_path = directory / "context.json"
    context_path.write_text(json.dumps(c.context))
    context_path.chmod(0o600)
    monkeypatch.setattr(linux, "host_clock", c.budget.clock)
    original_controller = linux_native.LinuxNativeController

    def controller(*args, **kwargs):
        value = original_controller(*args, **kwargs)
        c.owner.append(value)
        return value

    monkeypatch.setattr(linux_native, "LinuxNativeController", controller)
    monkeypatch.setattr(
        sys, "argv", ["pinned-driver", "--context", str(context_path)]
    )
    source = driver_source(attachment, pin, readiness_only=True)
    exec(compile(source, "pinned-readiness-driver", "exec"), {})
    summary = json.loads((directory / "linux-summary.json").read_text())
    assert summary["readiness_only"] is True
    assert c.budget.ledger.snapshot()["calls"] == 0
    assert not c.trial.jobs
    assert (c.budget.ledger._directory / "dispatch-fenced").exists()


def test_original_fence_does_not_touch_replacement_registry(
    managed_trial, shared_driver_context
):
    """A stale controller cannot fence another internally consistent identity."""
    import json

    from .shared_linux import fence_original

    c = managed_trial
    c.budget.host.submit(c.budget.spec.run_id, rehearsal=True)
    target = c.budget.ledger._directory / "identity.json"
    record = json.loads(target.read_text())
    other = c.budget.spec.model_copy(update={"budget_micro_usd": 1})
    record.update(spec=other.canonical_json, digest=other.digest)
    target.write_text(json.dumps(record))
    before = c.budget.ledger._path.read_bytes()
    assert not fence_original(shared_driver_context)
    assert not (target.parent / "dispatch-fenced").exists()
    assert c.budget.ledger._path.read_bytes() == before


def test_unavailable_boot_cannot_reconcile_guardian_accounting(
    shared_guardian_case, monkeypatch
):
    """Stop-only fallback must not manufacture continuity with the original boot."""
    import json

    from taskvalet.mixed_systemd import MixedSystemdHost
    from taskvalet.swarm_host import linux

    from .shared_linux import shared_guardian

    c = shared_guardian_case

    def unavailable():
        raise OSError("fixture boot clock unavailable")

    def stop(self, bound, **kwargs):
        assert self.execution.cleanup_clock().boot == "unavailable"
        return {"jobs_stopped": True, "accounting_reconciled": False}

    monkeypatch.setattr(linux, "host_clock", unavailable)
    monkeypatch.setattr(MixedSystemdHost, "stop", stop)
    shared_guardian(c.config)
    result = json.loads((c.directory / "driver-result.json").read_text())
    assert result["state"] == "failed"
    assert not result["cleanup"]["complete"]


def test_wrong_host_guardian_has_no_local_authority(
    shared_guardian_case, monkeypatch
):
    """Reject copied contexts before fencing, signalling, cancelling or receipts."""
    from taskvalet import lean_pool
    from taskvalet.swarm_run import RunRefused

    from .shared_linux import shared_guardian

    c = shared_guardian_case
    fence = c.ledger._directory / "dispatch-fenced"
    fence.unlink()
    monkeypatch.setattr(lean_pool, "host_identity", lambda: "f" * 64)
    before = c.ledger._path.read_bytes()
    with pytest.raises(RunRefused, match="host identity"):
        shared_guardian(c.config)
    assert not c.events
    assert not fence.exists()
    assert c.ledger._path.read_bytes() == before
    assert not (c.directory / "driver-result.json").exists()


@pytest.mark.parametrize("shared_linux_case", ["tls", "routed"], indirect=True)
@pytest.mark.parametrize("missing_reference", [False, True])
def test_shared_tls_bootstrap_carries_pinned_guardian_reference(
    shared_linux_case, missing_reference
):
    """The real controller pins guardian transport without relaxing simulated units."""
    import json

    from taskvalet.swarm_host.inventory import Inventory
    from taskvalet.swarm_run import RunRefused

    from .linux_native import LinuxNativeController

    c = shared_linux_case
    if c.budget.ledger.snapshot()["state"] == "prepared":
        c.budget.host.submit(c.budget.spec.run_id, rehearsal=True)
    inventory = Inventory(c.budget.ledger)
    inventory.unit(
        inventory.prefix + "controller.service", {"fixture_controller": True}
    )
    if missing_reference:
        if hasattr(c.trial, "attachment_reference"):
            del c.trial.attachment_reference
    owner = LinuxNativeController(
        c.trial,
        c.prepared,
        "normal",
        shared_context=c.context,
        original_budget=c.budget,
    )
    c.owner.append(owner)
    if missing_reference:
        with pytest.raises(RunRefused, match="pinned attachment"):
            owner.run(readiness_only=True)
        assert not c.starts
    else:
        owner.run(readiness_only=True)
        config = json.loads((owner.private / "guardian.json").read_text())
        assert config["job_transport"] == "fixture-tls/v1"
        assert config["network_attachment"] == c.trial.attachment_reference
        properties = next(
            properties
            for label, _, properties, _ in c.starts
            if label == "guardian"
        )
        assert "PrivateNetwork=yes" in properties
        assert "RestrictAddressFamilies=AF_UNIX" in properties
