"""Private control routing preserves end-to-end TLS and original process ownership."""

import importlib
import json
import socket
import subprocess
import sys
import time

import httpx
import pytest

try:
    importlib.import_module("taskvalet")
except ModuleNotFoundError as error:
    if error.name != "taskvalet":
        raise
    pytest.skip(
        "Optional Taskvalet SDK is not installed", allow_module_level=True
    )

pytestmark = pytest.mark.parametrize("managed_trial", ["routed"], indirect=True)


def test_control_clients_need_only_unix_sockets(managed_trial, monkeypatch):
    """The trusted client reaches its pinned TLS API without an IP connect route."""
    trial = managed_trial.trial
    fixture = trial.fixture
    original = socket.socket.connect

    def unix_only(connection, address):
        if connection.family != socket.AF_UNIX:
            raise AssertionError("Controller IP connections are forbidden")
        return original(connection, address)

    monkeypatch.setattr(socket.socket, "connect", unix_only)
    participant = trial.participants["a_hugin"]
    assert (
        participant.call("assignment", {"task": trial.tasks["a_hugin"]})[
            "agent"
        ]
        == trial.bindings["a_hugin"].actor
    )
    assert isinstance(participant._client._transport, httpx.HTTPTransport)
    assert fixture.route_owner.inventory()["roles"] == [
        "api",
        "forwarder",
        "supervisor",
    ]
    assert fixture.route_socket.stat().st_mode & 0o077 == 0


def test_original_archive_handoff_through_private_route(
    shared_archive_case, monkeypatch
):
    """All five original journals use end-to-end TLS through a Unix-only transport."""
    from .shared_linux_attachment import restore_attachment

    case = shared_archive_case
    original = socket.socket.connect

    def unix_only(connection, address):
        if connection.family != socket.AF_UNIX:
            raise AssertionError("Archive client must not open IP sockets")
        return original(connection, address)

    monkeypatch.setattr(socket.socket, "connect", unix_only)
    case.managed.budget.host.submit(
        case.managed.budget.spec.run_id, rehearsal=True
    )
    before = case.managed.status()
    trial, budget, _ = restore_attachment(
        case.context, case.path, case.pin, clock=case.managed.budget.clock
    )
    try:
        for role in trial.roles:
            while (step := trial.next_step(role)) is not None:
                assert not trial.members[role].invoke_result(*step)["is_error"]
        report = trial.report()
        assert report["selected_only"] and report["cross_team_reuse"]
        assert budget.ledger.snapshot() == before
        assert trial.bindings == case.managed.trial.bindings
    finally:
        trial.stack.close()


@pytest.mark.parametrize("shared_guardian_case", ["routed"], indirect=True)
def test_guardian_uses_unix_route_before_administrative_stop(
    shared_guardian_case, managed_trial, tls_guardian_job, monkeypatch
):
    """Retain the route for exact guardian cleanup; require its independent exit later."""
    from .shared_linux import shared_guardian

    trial = managed_trial.trial
    original = socket.socket.connect

    def unix_only(connection, address):
        if connection.family != socket.AF_UNIX:
            raise AssertionError("Guardian IP connections are forbidden")
        return original(connection, address)

    monkeypatch.setattr(socket.socket, "connect", unix_only)
    c = shared_guardian_case
    shared_guardian(c.config)
    result = json.loads((c.directory / "driver-result.json").read_text())
    assert result["cleanup"]["complete"]
    assert result["cleanup"]["jobs"] == [tls_guardian_job["a_hugin"]["id"]]
    assert trial.fixture.route_owner.process.poll() is None
    assert (
        trial.fixture.queue.get(
            trial.fixture.project,
            trial.bindings["b_coding"].actor,
            tls_guardian_job["b_coding"]["id"],
        )["state"]
        == "queued"
    )
    # The outer routed-trial finalizer runs after original managed cleanup.
    trial.finish_request = (c.config["shared_context"], result)


@pytest.mark.parametrize("role", ["api", "forwarder"])
def test_owned_child_failure_stops_route_without_replacement(
    managed_trial, role
):
    """The supervisor stops original children rather than replacing failed services."""
    owner = managed_trial.trial.fixture.route_owner
    original = owner.inventory()
    owner.fail_child(role)
    owner.process.wait(timeout=5)
    result = owner.stop()
    assert result["complete"] and result["reason"] == "owned_child_lost"
    assert result["processes"] == original["processes"]
    assert set(result["child_returncodes"]) == {"api", "forwarder"}
    assert not managed_trial.trial.fixture.route_socket.exists()


def test_lost_supervisor_never_manufactures_cleanup(managed_trial):
    """Parent-loss fallback closes original children but cannot attest cleanup."""
    from taskvalet.swarm_run import RunRefused

    fixture = managed_trial.trial.fixture
    owner = fixture.route_owner
    owner.process.kill()
    owner.process.wait(timeout=2)
    cutoff = time.monotonic() + 2
    client = managed_trial.trial.participants["a_hugin"]._client
    while time.monotonic() < cutoff:
        try:
            client.get("/api/v1/board", timeout=0.1)
        except httpx.TransportError:
            break
        time.sleep(0.02)
    else:
        pytest.fail("Orphaned control route stayed reachable")
    assert owner.stop()["complete"] is False
    assert not (owner.directory / "result.json").exists()
    with pytest.raises(RunRefused, match="unavailable"):
        fixture._start_server()


@pytest.mark.parametrize("routed_trial", [10], indirect=True)
def test_administrative_deadline_stops_owned_processes(
    managed_trial, shared_archive_case, routed_trial
):
    """The earlier administrative deadline cannot renew either original clock."""
    owner = managed_trial.trial.fixture.route_owner
    before = managed_trial.status()
    owner.process.wait(timeout=11)
    result = owner.stop()
    assert result["complete"] and result["reason"] == "deadline"
    assert result["stopped_monotonic"] <= owner._inventory["ceiling_monotonic"]
    assert result["stopped_wall"] <= owner._inventory["ceiling_wall"]
    assert managed_trial.status() == before


def test_unconfirmed_work_cannot_stop_administrative_route(shared_archive_case):
    """A refused guardian result keeps the route available for original cleanup."""
    from taskvalet.swarm_run import RunRefused

    case = shared_archive_case
    report = {
        "format": "taskvalet.mixed-driver-result/v1",
        "context_sha256": case.context["sha256"],
        "execution_id": case.context["execution_id"],
        "state": "failed",
        "cleanup": {
            "complete": False,
            "jobs": [],
            "errors": ["UnknownOriginalJob"],
        },
    }
    owner = case.managed.trial.fixture.route_owner
    with pytest.raises(RunRefused, match="Confirm original guardian"):
        owner.finish(case.context, report)
    assert owner.process.poll() is None
    assert not (owner.directory / "stop.json").exists()


def test_wrong_ca_is_rejected_through_private_route(shared_archive_case):
    """Unix routing does not bypass the original end-to-end TLS trust pin."""
    from taskvalet.models import TaskError

    from .shared_linux_attachment import restore_attachment

    case = shared_archive_case
    case.managed.budget.host.submit(
        case.managed.budget.spec.run_id, rehearsal=True
    )
    case.managed.trial.fixture.ca_file.write_bytes(b"replaced CA")
    with pytest.raises(TaskError, match="CA"):
        restore_attachment(
            case.context, case.path, case.pin, clock=case.managed.budget.clock
        )


@pytest.mark.parametrize("tls_child_context", ["routed"], indirect=True)
def test_controller_exit_keeps_original_route_for_cleanup(
    tls_child_context, managed_trial
):
    """A controller submits an owned job over the route; cleanup survives its exit."""
    import select
    from pathlib import Path

    from .tls_fixture import fixture_environment, isolated_command

    managed, context, value = tls_child_context
    assert managed is managed_trial
    fixture = managed.trial.fixture
    process = managed.launch(
        isolated_command(
            "tests.model_relay.tls_controlled", "submit", str(context)
        ),
        env=fixture_environment(fixture.root),
        start_new_session=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert select.select([process.stdout], [], [], 10)[
            0
        ], "Original controller never submitted"
        assert process.stdout.readline().strip() == "submitted"
        job = json.loads(Path(value["result"]).read_text())["job"]
        process.kill()
        process.wait(timeout=2)
        assert fixture.route_owner.process.poll() is None
        cleanup = managed.cancel()
        assert cleanup["complete"]
        assert (
            fixture.queue.get(
                fixture.project, managed.trial.bindings["a_hugin"].actor, job
            )["state"]
            == "cancelled"
        )
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=2)


@pytest.mark.parametrize("drift", ["scope", "socket"])
def test_private_route_refuses_replaced_pins(shared_archive_case, drift):
    """Changed scope bytes or socket inode cannot acquire the existing API route."""
    from taskvalet.swarm_run import RunRefused

    from .private_api_route import validate_route

    case = shared_archive_case
    descriptor = json.loads(case.path.read_text())["transport"]
    owner = case.managed.trial.fixture.route_owner
    if drift == "scope":
        scope = json.loads((owner.directory / "scope.json").read_text())
        scope["cleanup_monotonic_deadline"] += 100
        from taskvalet.swarm_host.notebook_profile import save_private

        save_private(owner.directory / "scope.json", scope)
        with pytest.raises(RunRefused, match="scope pin"):
            validate_route(
                owner.root, descriptor["route"], descriptor["origin"]
            )
    else:
        path = case.managed.trial.fixture.route_socket
        path.unlink()
        replacement = socket.socket(socket.AF_UNIX)
        try:
            replacement.bind(str(path))
            path.chmod(0o600)
            with pytest.raises(RunRefused, match="socket changed"):
                validate_route(
                    owner.root, descriptor["route"], descriptor["origin"]
                )
            result = owner.stop()
            assert not result["complete"] and path.exists()
        finally:
            replacement.close()


def test_ambiguous_admin_receipt_cannot_confirm_cleanup(managed_trial):
    """A missing or altered original child exit remains unconfirmed."""
    from taskvalet.swarm_host.notebook_profile import save_private

    owner = managed_trial.trial.fixture.route_owner
    original = owner.stop()
    assert original["complete"]
    altered = {**original, "child_returncodes": {"api": None, "forwarder": 0}}
    save_private(owner.directory / "result.json", altered)
    assert owner.stop()["complete"] is False


@pytest.mark.parametrize(
    "shared_guardian_case", ["routed-running"], indirect=True
)
def test_guardian_fences_work_after_lost_route_supervision(
    shared_guardian_case, managed_trial, tls_guardian_job, monkeypatch
):
    """Lost supervision fences the same live run and retains job uncertainty."""
    import threading
    from types import SimpleNamespace

    from . import shared_linux

    c = shared_guardian_case
    owner = managed_trial.trial.fixture.route_owner
    previous_time = shared_linux.time
    fenced = c.ledger._directory / "dispatch-fenced"

    def sleep(seconds):
        if fenced.exists():
            previous_time.sleep(seconds)
        else:
            time.sleep(min(seconds, 0.02))

    monkeypatch.setattr(
        shared_linux,
        "time",
        SimpleNamespace(
            monotonic=previous_time.monotonic,
            time=previous_time.time,
            sleep=sleep,
        ),
    )

    def lose_owner():
        cutoff = time.monotonic() + 5
        from pathlib import Path

        while not Path(c.config["ready"]).exists():
            if time.monotonic() >= cutoff:
                return
            time.sleep(0.01)
        owner.process.kill()
        owner.process.wait(timeout=2)

    thread = threading.Thread(target=lose_owner)
    thread.start()
    try:
        shared_linux.shared_guardian(c.config)
    finally:
        thread.join(timeout=6)
        assert not thread.is_alive()
    result = json.loads((c.directory / "driver-result.json").read_text())
    trigger = json.loads(
        __import__("pathlib").Path(c.config["receipt"]).read_text()
    )["trigger"]
    assert trigger["reason"] == "control_route_unavailable"
    assert fenced.exists() and not result["cleanup"]["complete"]
    assert not owner.stop()["complete"]


@pytest.mark.skipif(
    sys.platform != "darwin"
    or __import__("os").environ.get("TASK004_NATIVE_TRANSPORT") != "1",
    reason="Explicit pinned native runtime opt-in required",
)
def test_shared_native_unix_flow(managed_trial, tmp_path, monkeypatch):
    """Real native clients use the route; final completion also stops admin children."""
    from .shared_runner_flow import run_shared_native_flow

    report = run_shared_native_flow(
        managed_trial, tmp_path / "native-route", monkeypatch, network=True
    )
    assert (
        report["shared_execution"]["terminal"]
        and report["control_completion"]["complete"]
    )
    assert not report["control_completion"]["host_qualified"]
    assert len(report["native"]["native_runs"]) == 5
    coding = [
        value
        for value in report["native"]["native_runs"].values()
        if value["runtime"] == "codex"
    ]
    assert len(coding) == 2 and all(
        value["control_socket_mask_checked"] for value in coding
    )


def test_committed_reply_loss_keeps_original_request(shared_archive_case):
    """An interrupted TLS reply through the Unix route reconciles one original job."""
    import hashlib
    from dataclasses import asdict

    from taskvalet.models import TaskError
    from taskvalet.swarm_host.inventory import Inventory
    from taskvalet.worker import read_journal

    case = shared_archive_case
    managed = case.managed
    managed.admit()
    trial = managed.trial
    participant = trial.participants["a_hugin"]
    path = (
        trial.fixture.prefix
        + "/research/assignments/"
        + trial.assignments["a_hugin"]["id"]
        + "/compute/jobs"
    )
    trial.fixture.drop_next(path)
    with pytest.raises((TaskError, httpx.HTTPError)):
        participant.call(
            "compute_submit",
            {
                "task": trial.tasks["a_hugin"],
                "source": trial.sources["a_hugin"],
            },
        )
    original = read_journal(participant._path)["pending"]["payload"][
        "request_id"
    ]
    Inventory(managed.budget.ledger).job(
        original,
        "a_hugin",
        {
            "binding": asdict(trial.bindings["a_hugin"]),
            "compute_binding": trial.fixture.binding.model_dump(mode="json"),
            "source_sha256": hashlib.sha256(
                trial.sources["a_hugin"].encode()
            ).hexdigest(),
        },
    )
    participant.call("resume")
    state = read_journal(participant._path)
    assert (
        state.get("pending") is None and state["last_result"]["id"] == original
    )
    with trial.fixture.queue._db() as db:
        assert (
            db.execute("SELECT count(*) FROM compute_jobs").fetchone()[0] == 1
        )
