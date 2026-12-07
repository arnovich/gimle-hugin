"""Independent local processes retain exact original network cleanup authority."""

import hashlib
import importlib
import json
import select
import subprocess
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

import pytest

try:
    importlib.import_module("taskvalet")
except ModuleNotFoundError as error:
    if error.name != "taskvalet":
        raise
    pytest.skip(
        "Optional Taskvalet SDK is not installed", allow_module_level=True
    )
fixture_environment = importlib.import_module(
    ".tls_fixture", __package__
).fixture_environment
isolated_command = importlib.import_module(
    ".tls_fixture", __package__
).isolated_command


def test_independent_network_canceller_after_controller_exit(tls_child_context):
    """Cancel original jobs from a separate process after controller exit."""
    managed, context, value = tls_child_context
    fixture = managed.trial.fixture
    unrelated = managed.trial.participants["b_coding"].call(
        "compute_submit",
        {
            "task": managed.trial.tasks["b_coding"],
            "source": managed.trial.sources["b_coding"],
        },
    )
    before = managed.status()
    command = isolated_command("tests.model_relay.tls_controlled")
    process = managed.launch(
        [*command, "submit", str(context)],
        start_new_session=True,
        env=fixture_environment(fixture.root),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert select.select([process.stdout], [], [], 10)[
            0
        ], "Controller never submitted"
        assert process.stdout.readline().strip() == "submitted"
        job = json.loads(Path(value["result"]).read_text())["job"]
        process.kill()
        process.wait(timeout=3)
        assert fixture._process.poll() is None
        cancelled = subprocess.run(
            [*command, "cancel", str(context)],
            env=fixture_environment(fixture.root),
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert cancelled.returncode == 0, cancelled.stderr
        receipt = json.loads(Path(value["result"]).read_text())
        assert receipt["network_jobs_confirmed"] and receipt["jobs"] == [job]
        assert not receipt["physical_cleanup_attested"]
        assert (
            fixture.queue.get(
                fixture.project, managed.trial.bindings["a_hugin"].actor, job
            )["state"]
            == "cancelled"
        )
        assert (
            fixture.queue.get(
                fixture.project,
                managed.trial.bindings["b_coding"].actor,
                unrelated["id"],
            )["state"]
            == "queued"
        )
        assert managed.cancel()["complete"]
        after = managed.status()
        for key in (
            "spec_sha256",
            "calls",
            "exposure_micro_usd",
            "work_wall_deadline",
            "work_monotonic_deadline",
            "cleanup_wall_deadline",
            "cleanup_monotonic_deadline",
        ):
            assert after[key] == before[key]
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=3)


def test_unreachable_api_cannot_confirm_cleanup(tls_managed_trial):
    """Retain cleanup uncertainty when original network resources are unreachable."""
    managed = tls_managed_trial
    managed.admit()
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
    assert not result["is_error"]
    managed.trial.fixture._stop_server()
    cleanup = managed.cancel()
    assert not cleanup["complete"]
    assert cleanup["errors"][0]["resource"] == result["content"]["id"]


def test_missing_network_job_remains_unconfirmed(tls_managed_trial):
    """Refuse to interpret a missing original job as completed cleanup."""
    managed = tls_managed_trial
    managed.admit()
    identity = str(uuid4())
    managed.inventory.job(
        identity,
        "a_hugin",
        {
            "binding": asdict(managed.trial.bindings["a_hugin"]),
            "source_sha256": hashlib.sha256(
                managed.trial.sources["a_hugin"].encode()
            ).hexdigest(),
        },
    )
    cleanup = managed.cancel()
    assert (
        not cleanup["complete"] and cleanup["errors"][0]["resource"] == identity
    )
    assert not any(
        e["path"].endswith("/cancel") for e in managed.trial.fixture.events()
    )


def test_child_refuses_changed_ca_pin_before_network(tls_child_context):
    """Reject changed trust before submitting or cancelling original work."""
    from taskvalet.swarm_host.notebook_profile import save_private

    managed, context, value = tls_child_context
    before = len(managed.trial.fixture.events())
    save_private(context, {**value, "ca_sha256": "0" * 64})
    result = subprocess.run(
        isolated_command(
            "tests.model_relay.tls_controlled", "cancel", str(context)
        ),
        env=fixture_environment(managed.trial.fixture.root),
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert (
        result.returncode != 0
        and "CA differs from its original byte pin" in result.stderr
    )
    assert len(managed.trial.fixture.events()) == before


def test_late_network_cancellation_keeps_cleanup_unconfirmed(
    tls_managed_trial, monkeypatch
):
    """A successful response after the cleanup cutoff cannot confirm completion."""
    from types import SimpleNamespace

    from . import tls_fixture

    managed = tls_managed_trial
    managed.admit()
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
    assert not result["is_error"]
    client = managed.trial.participants["a_hugin"]._client
    original_request = client.request
    now = [100.0]

    def late_response(method, *args, **kwargs):
        response = original_request(method, *args, **kwargs)
        if method == "POST":
            now[0] += 100
        return response

    monkeypatch.setattr(
        tls_fixture, "time", SimpleNamespace(monotonic=lambda: now[0])
    )
    monkeypatch.setattr(client, "request", late_response)
    cleanup = managed.cancel()
    assert not cleanup["complete"]
    assert cleanup["errors"][0]["resource"] == result["content"]["id"]
