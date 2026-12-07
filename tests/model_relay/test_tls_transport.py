"""Actual TLS wire transport retains the original participant and worker contracts."""

import hashlib
import importlib
import os
import sys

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
read_journal = importlib.import_module("taskvalet.worker").read_journal


def test_participant_and_worker_use_separate_tls_api(tls_trial, monkeypatch):
    """Carry participant and synthetic worker commits through the independent API."""
    trial = tls_trial
    fixture = trial.fixture

    def forbidden(*args, **kwargs):
        raise AssertionError(
            "Parent-side queue cannot replace worker API traffic"
        )

    monkeypatch.setattr(fixture.queue, "claim", forbidden)
    monkeypatch.setattr(fixture.queue, "finish", forbidden)
    producer = trial.members["a_hugin"]
    operation = trial.next_step("a_hugin")
    result = producer.invoke_result(*operation)
    assert not result["is_error"]
    job = trial.jobs["a_hugin"]
    assert (
        trial.participants["a_hugin"].call("compute_job", {"job": job["id"]})[
            "state"
        ]
        == "completed"
    )
    paths = [event["path"] for event in fixture.events()]
    assert any(path.endswith("/workers") for path in paths)
    assert any(path.endswith("/claim") for path in paths)
    assert any(path.endswith("/complete") for path in paths)
    assert fixture.server_pid != os.getpid()
    assert isinstance(
        trial.participants["a_hugin"]._client._transport, httpx.HTTPTransport
    )


def test_tls_rejects_wrong_trust_and_ambient_proxy(tls_trial, monkeypatch):
    """Require the original local trust and origin despite ambient configuration."""
    fixture = tls_trial.fixture
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("SSL_CERT_FILE", "/nonexistent-personal-ca")
    client = fixture.client(
        fixture.auth.issue(None, [fixture.project], role="reader")
    )
    assert client.get("/api/v1/board").status_code == 200
    with httpx.Client(
        base_url=fixture.origin, trust_env=False, timeout=2
    ) as untrusted:
        with pytest.raises(httpx.ConnectError):
            untrusted.get("/api/v1/board")
    with pytest.raises(ValueError, match="origin"):
        client.get("https://example.invalid/api/v1/board")


def test_committed_job_reply_loss_retains_original_request(tls_trial):
    """Reconcile the original job after a committed reply is lost."""
    trial = tls_trial
    participant = trial.participants["a_hugin"]
    fixture = trial.fixture
    suffix = (
        "/research/assignments/"
        + trial.assignments["a_hugin"]["id"]
        + "/compute/jobs"
    )
    fixture.drop_next(fixture.prefix + suffix)
    with pytest.raises((TaskError, httpx.HTTPError)):
        participant.call(
            "compute_submit",
            {
                "task": trial.tasks["a_hugin"],
                "source": trial.sources["a_hugin"],
            },
        )
    pending = read_journal(participant._path)["pending"]
    assert pending is not None
    identity = pending["payload"]["request_id"]
    participant.call("resume")
    assert read_journal(participant._path).get("pending") is None
    job = read_journal(participant._path)["last_result"]
    assert job["id"] == identity
    assert (
        job["request"]["source_sha256"]
        == hashlib.sha256(trial.sources["a_hugin"].encode()).hexdigest()
    )
    with fixture.queue._db() as db:
        assert (
            db.execute("SELECT count(*) FROM compute_jobs").fetchone()[0] == 1
        )


def test_shared_runner_uses_real_tls_without_transport_substitution(
    tls_managed_trial, tmp_path, monkeypatch
):
    """Drive the actual runner and guarded handoff through real TLS."""
    from taskvalet import pool_runner

    from .shared_runner_flow import run_shared_native_flow

    original = pool_runner.httpx.Client
    report = run_shared_native_flow(
        tls_managed_trial,
        tmp_path / "wire-runner",
        monkeypatch,
        network=True,
        native_clients=False,
    )
    assert pool_runner.httpx.Client is original
    assert report["dispatches"] == 1
    assert report["shared_execution"]["terminal"]
    assert report["shared_execution"]["report"]["accounting_reconciled"]
    assert (
        report["native"]["selected_only"]
        and report["native"]["cross_team_reuse"]
    )
    assert report["api_transport"] == "real TLS HTTPTransport"
    assert report["native_client_boundary"] == "scripted tool calls"


@pytest.mark.skipif(
    sys.platform != "darwin"
    or os.environ.get("TASK004_NATIVE_TRANSPORT") != "1",
    reason="Explicit pinned native runtime opt-in required",
)
def test_shared_tls_with_actual_native_clients(
    tls_managed_trial, tmp_path, monkeypatch
):
    """Exercise all five real native clients with deterministic providers over TLS."""
    from .shared_runner_flow import run_shared_native_flow

    report = run_shared_native_flow(
        tls_managed_trial,
        tmp_path / "native-wire-runner",
        monkeypatch,
        network=True,
    )
    assert report["shared_execution"]["terminal"]
    assert len(report["native"]["native_runs"]) == 5
    assert report["native"]["managed_cleanup"]["complete"]


def test_committed_dispatch_reply_loss_has_one_original_receipt(tls_pool_case):
    """Replay one dispatch receipt without creating another execution."""
    case = tls_pool_case
    path = case.path + "/dispatch"
    case.fixture.drop_next(path)
    with pytest.raises(httpx.RemoteProtocolError):
        case.client.post(path, json=case.dispatch)
    original = case.fixture.owner.get(
        case.fixture.prefix + "/compute/pools/" + case.execution["id"]
    ).json()
    assert original["dispatch"] is not None
    replay = case.client.post(path, json=case.dispatch)
    assert replay.status_code == 200 and replay.json() == original["dispatch"]
    assert original["deadline"] == case.execution["deadline"]
    with case.fixture.service.pools._db() as db:
        assert (
            db.execute("SELECT count(*) FROM pool_dispatches").fetchone()[0]
            == 1
        )


def test_committed_report_reply_loss_replays_the_same_sequence(tls_pool_case):
    """Reconcile a terminal report and refuse changed same-sequence content."""
    from taskvalet.pool_models import MixedPoolReport

    case = tls_pool_case
    dispatch = case.client.post(case.path + "/dispatch", json=case.dispatch)
    dispatch.raise_for_status()
    report = MixedPoolReport(
        kind="mixed-swarm/v1",
        run_spec_sha256=case.profile.run_spec_sha256,
        revision=1,
        sequence=1,
        state="stopped",
        event="stopped",
        dispatch_request_id=case.dispatch["request_id"],
        units=[
            {
                "slot_id": slot,
                "unit": unit,
                "active": False,
                "cgroup_empty": True,
            }
            for slot, unit in case.profile.unit_slots().items()
        ],
        jobs_stopped=True,
        accounting_reconciled=True,
    ).model_dump(mode="json", exclude={"host"})
    body = {"session_id": case.session, "report": report}
    case.fixture.drop_next(case.path + "/report")
    with pytest.raises(httpx.RemoteProtocolError):
        case.client.post(case.path + "/report", json=body)
    committed = case.fixture.owner.get(
        case.fixture.prefix + "/compute/pools/" + case.execution["id"]
    ).json()
    replay = case.client.post(case.path + "/report", json=body)
    assert replay.status_code == 200
    assert (
        replay.json()["terminal"]
        and replay.json()["report"] == committed["report"]
    )
    changed = {
        **body,
        "report": {**report, "state": "failed", "event": "failed"},
    }
    assert (
        case.client.post(case.path + "/report", json=changed).status_code == 409
    )


@pytest.mark.parametrize("drift", ["credential", "project", "session"])
def test_real_tls_authorization_refuses_without_dispatch(tls_pool_case, drift):
    """Reject each authority mismatch before committing a dispatch."""
    from uuid import uuid4

    case = tls_pool_case
    path, body, client = (
        case.path + "/dispatch",
        dict(case.dispatch),
        case.client,
    )
    if drift == "credential":
        client = case.fixture.client(
            case.fixture.auth.issue(None, [case.fixture.project], role="reader")
        )
    elif drift == "project":
        path = path.replace(case.fixture.project, "fixture_other")
    else:
        body["session_id"] = str(uuid4())
    response = client.post(path, json=body)
    assert response.status_code == (409 if drift == "session" else 403)
    with case.fixture.service.pools._db() as db:
        assert (
            db.execute("SELECT count(*) FROM pool_dispatches").fetchone()[0]
            == 0
        )


def test_tls_children_ignore_ambient_secrets_and_startup_hooks(
    tmp_path, monkeypatch
):
    """Only explicit fixture imports and private config reach isolated API startup."""
    from . import tls_fixture
    from .coordination import CoordinationTrial

    hooks = tmp_path / "ambient-hooks"
    hooks.mkdir()
    marker = tmp_path / "startup-hook-ran"
    (hooks / "sitecustomize.py").write_text(
        "from pathlib import Path\nPath(" + repr(str(marker)) + ").touch()\n"
    )
    monkeypatch.setenv("PYTHONPATH", str(hooks))
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "synthetic-canary")
    monkeypatch.setenv("OPENSSL_CONF", str(tmp_path / "invalid-openssl.cnf"))
    original = tls_fixture.subprocess.Popen

    def isolated_process(command, *args, **kwargs):
        environment = kwargs.get("env", {})
        assert "AWS_SECRET_ACCESS_KEY" not in environment
        assert "PYTHONPATH" not in environment
        if command[0] == sys.executable:
            assert "-I" in command and "-B" in command
        assert environment["OPENSSL_CONF"] == os.devnull
        return original(command, *args, **kwargs)

    monkeypatch.setattr(tls_fixture.subprocess, "Popen", isolated_process)
    with CoordinationTrial(
        tmp_path / "isolated-tls", fixture_factory=tls_fixture.TLSFixture
    ) as trial:
        assert trial.fixture.owner.get("/api/v1/board").status_code == 200
    assert not marker.exists()
