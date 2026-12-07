"""Pinned archive restoration and guardian cancellation cross the actual TLS API."""

import importlib
import json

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
TaskError = importlib.import_module("taskvalet.models").TaskError
Inventory = importlib.import_module("taskvalet.swarm_host.inventory").Inventory
RunRefused = importlib.import_module("taskvalet.swarm_run").RunRefused
restore_attachment = importlib.import_module(
    ".shared_linux_attachment", __package__
).restore_attachment

pytestmark = pytest.mark.parametrize("managed_trial", ["tls"], indirect=True)


def test_original_archive_handoff_keeps_pinned_tls(
    shared_archive_case, monkeypatch
):
    """Restore all five original journals without credentials or server replacement."""
    case = shared_archive_case
    original = case.managed
    from taskvalet.auth import Credentials

    from .tls_fixture import TLSFixture

    monkeypatch.setattr(
        Credentials, "issue", lambda *a, **k: pytest.fail("No issuance")
    )
    monkeypatch.setattr(
        TLSFixture, "_start_server", lambda *a: pytest.fail("No API restart")
    )
    original.budget.host.submit(original.budget.spec.run_id, rehearsal=True)
    before = original.status()
    trial, budget, _ = restore_attachment(
        case.context, case.path, case.pin, clock=original.budget.clock
    )
    try:
        assert trial.bindings == original.trial.bindings
        assert budget.ledger.snapshot() == before
        for role, participant in trial.participants.items():
            assert (
                participant.identity
                == original.trial.participants[role].identity
            )
            assert isinstance(
                participant._client._transport, httpx.HTTPTransport
            )
        for role in trial.roles:
            while (step := trial.next_step(role)) is not None:
                assert not trial.members[role].invoke_result(*step)["is_error"]
        report = trial.report()
        assert report["selected_only"] and report["cross_team_reuse"]
        assert original.trial.fixture._process.poll() is None
    finally:
        trial.stack.close()
    assert original.trial.fixture._process.poll() is None


@pytest.mark.parametrize("shared_guardian_case", ["tls"], indirect=True)
def test_guardian_uses_original_tls_job_authority(
    shared_guardian_case, managed_trial, tls_guardian_job, monkeypatch
):
    """The guardian cancels inventoried jobs over TLS after stopping the controller."""
    from taskvalet.swarm_host import fixture_services

    from .shared_linux import shared_guardian

    c = shared_guardian_case
    trial = managed_trial.trial
    job = tls_guardian_job["a_hugin"]
    monkeypatch.setattr(
        fixture_services,
        "cancel_until",
        lambda *a: pytest.fail("No local DB cancellation"),
    )
    from . import shared_tls_attachment

    shared_tls_attachment.read_network_attachment(
        c.config["shared_context"], c.config["network_attachment"]
    )
    original_cancel = shared_tls_attachment.cancel_attached_job

    def observed_cancel(*args):
        assert (
            "stop",
            Inventory(c.ledger).prefix + "controller.service",
        ) in c.events
        try:
            value = original_cancel(*args)
            c.events.append(("network-cancel", "confirmed"))
            return value
        except Exception as error:
            c.events.append(("network-cancel", repr(error)))
            raise

    monkeypatch.setattr(
        shared_tls_attachment, "cancel_attached_job", observed_cancel
    )
    shared_guardian(c.config)
    result = json.loads((c.directory / "driver-result.json").read_text())
    assert result["cleanup"]["complete"] and result["cleanup"]["jobs"] == [
        job["id"]
    ], (result, c.events)
    assert (
        trial.fixture.queue.get(
            trial.fixture.project,
            trial.bindings["b_coding"].actor,
            tls_guardian_job["b_coding"]["id"],
        )["state"]
        == "queued"
    )
    assert any(
        e["path"].endswith("/" + job["id"] + "/cancel")
        for e in trial.fixture.events()
    )


@pytest.mark.parametrize("drift", ["ca", "origin", "run", "pending"])
def test_archive_refuses_drift_without_transport_fallback(
    shared_archive_case, monkeypatch, drift
):
    """Changed trust, origin or journal state cannot attach or replay work."""
    import hashlib
    from uuid import uuid4

    from taskvalet.swarm_host.notebook_profile import save_private

    case = shared_archive_case
    trial = case.managed.trial
    data = json.loads(case.path.read_text())
    expected = case.pin
    if drift == "ca":
        trial.fixture.ca_file.write_bytes(b"changed CA")
    elif drift == "origin":
        data["transport"]["origin"] = "https://example.invalid"
        save_private(case.path, data)
        expected = hashlib.sha256(case.path.read_bytes()).hexdigest()
    else:
        journal = trial.participants["a_hugin"]._path
        state = json.loads(journal.read_text())
        state["run_id" if drift == "run" else "pending"] = (
            str(uuid4()) if drift == "run" else {"sentinel": "never-replay"}
        )
        save_private(journal, state)
    case.managed.budget.host.submit(
        case.managed.budget.spec.run_id, rehearsal=True
    )
    before = len(trial.fixture.events())
    with pytest.raises((RunRefused, TaskError, ValueError, RuntimeError)):
        restore_attachment(
            case.context, case.path, expected, clock=case.managed.budget.clock
        )
    assert len(trial.fixture.events()) == before


@pytest.mark.parametrize("shared_guardian_case", ["tls"], indirect=True)
@pytest.mark.parametrize(
    "drift", ["ca", "pin", "missing_ref", "unreachable", "missing_job"]
)
def test_guardian_failed_transport_still_fences_without_local_fallback(
    shared_guardian_case, managed_trial, tls_guardian_job, monkeypatch, drift
):
    """A refused API transport withholds readiness and retains cleanup uncertainty."""
    from taskvalet.swarm_host import fixture_services

    from .shared_linux import shared_guardian

    c = shared_guardian_case
    trial = managed_trial.trial
    if drift == "ca":
        trial.fixture.ca_file.write_bytes(b"changed CA")
    elif drift == "pin":
        c.config["network_attachment"]["sha256"] = "0" * 64
    elif drift == "missing_ref":
        del c.config["network_attachment"]
    elif drift == "missing_job":
        with trial.fixture.queue._db() as db:
            db.execute(
                "DELETE FROM compute_jobs WHERE id=?",
                (tls_guardian_job["a_hugin"]["id"],),
            )
    else:
        trial.fixture._stop_server()
    monkeypatch.setattr(
        fixture_services,
        "cancel_until",
        lambda *a: pytest.fail("No local fallback"),
    )
    shared_guardian(c.config)
    result = json.loads((c.directory / "driver-result.json").read_text())
    assert not result["cleanup"]["complete"] and result["cleanup"]["errors"]
    if drift != "missing_job":
        assert not __import__("pathlib").Path(c.config["ready"]).exists()
    assert (c.ledger._directory / "dispatch-fenced").exists()
    assert (
        "stop",
        Inventory(c.ledger).prefix + "controller.service",
    ) in c.events


@pytest.mark.parametrize("shared_guardian_case", ["tls"], indirect=True)
def test_guardian_does_not_resume_original_pending_write(
    shared_guardian_case, managed_trial, tls_guardian_job, monkeypatch
):
    """Stopping can cancel original jobs while leaving uncertain journal work intact."""
    from taskvalet.participation import Participant
    from taskvalet.swarm_host.notebook_profile import save_private

    from .shared_linux import shared_guardian

    c = shared_guardian_case
    journal = managed_trial.trial.participants["a_hugin"]._path
    data = json.loads(journal.read_text())
    data["pending"] = {"sentinel": "no-replay-during-cleanup"}
    save_private(journal, data)
    monkeypatch.setattr(
        Participant, "call", lambda *a, **k: pytest.fail("No pending replay")
    )
    shared_guardian(c.config)
    result = json.loads((c.directory / "driver-result.json").read_text())
    assert result["cleanup"]["complete"]
    assert json.loads(journal.read_text()) == data


@pytest.mark.parametrize("shared_guardian_case", ["tls"], indirect=True)
def test_transport_setup_cannot_extend_job_cleanup_deadline(
    shared_guardian_case, managed_trial, tls_guardian_job, monkeypatch
):
    """Time spent reopening pinned clients remains inside the original job bound."""
    from types import SimpleNamespace

    from taskvalet.swarm_host.recovery import sealed_resources

    from . import shared_tls_attachment as transport

    c = shared_guardian_case
    data = transport.read_network_attachment(
        c.config["shared_context"], c.config["network_attachment"]
    )
    records, invalid = sealed_resources(
        c.ledger._directory, managed_trial.budget.spec
    )
    assert not invalid
    job = next(item for item in records if item["kind"] == "job")
    now = [0.0]
    original_client = transport.AttachedTLSFixture.client

    def slow_client(*args):
        client = original_client(*args)
        now[0] = 3.0
        return client

    monkeypatch.setattr(
        transport, "time", SimpleNamespace(monotonic=lambda: now[0])
    )
    monkeypatch.setattr(transport.AttachedTLSFixture, "client", slow_client)
    before = len(managed_trial.trial.fixture.events())
    with pytest.raises(TimeoutError):
        transport.cancel_attached_job(c.config["shared_context"], data, job, 2)
    assert len(managed_trial.trial.fixture.events()) == before
