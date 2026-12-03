"""Both native dialects must share the existing durable Taskvalet budget."""

import importlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event

import httpx
import pytest

from .fake_provider import TOOL_SCHEMA

pytest.importorskip("taskvalet")
RunRefused = importlib.import_module("taskvalet.swarm_run").RunRefused
MeteredGateway = importlib.import_module(
    ".metered_gateway", __package__
).MeteredGateway


def native_request(dialect: str) -> dict:
    """Build a small native request with an actual nested local-tool schema."""
    tool = {
        "name": "fixture_evidence",
        "description": "Fixture",
        "parameters": TOOL_SCHEMA,
    }
    if dialect == "hugin":
        return {
            "model": "synthetic-only",
            "messages": [{"role": "user", "content": "fixture"}],
            "tools": [{"type": "function", "function": tool}],
            "max_completion_tokens": 128,
        }
    return {
        "model": "synthetic-only",
        "input": [{"role": "user", "content": "fixture"}],
        "tools": [
            {
                "type": "namespace",
                "name": "mcp__fixture",
                "tools": [{"type": "function", **tool}],
            }
        ],
        "stream": True,
        "store": False,
    }


@pytest.mark.parametrize("member", ["hugin", "codex"])
def test_reservation_precedes_native_dispatch_and_replay_refused(
    shared_budget, synthetic_upstream, member
):
    """Check reservation precedes native dispatch and replay refused."""
    gateway = MeteredGateway(shared_budget, synthetic_upstream)
    body = native_request(member)
    result = gateway.exchange(
        member, shared_budget.tokens[member], "attempt-1", body
    )
    assert result["content_type"] == (
        "application/json" if member == "hugin" else "text/event-stream"
    )
    assert (
        gateway.observations[0]["before_dispatch"]["exposure_micro_usd"] == 10
    )
    assert gateway.observations[0]["before_dispatch"]["unsettled_calls"] == 1
    assert shared_budget.ledger.snapshot()["exposure_micro_usd"] == 5
    assert shared_budget.ledger.snapshot()["unsettled_calls"] == 0
    with pytest.raises(RunRefused, match="replay"):
        gateway.exchange(
            member, shared_budget.tokens[member], "attempt-1", body
        )
    assert len(synthetic_upstream.requests) == 1


@pytest.mark.parametrize(
    "synthetic_upstream",
    ["missing_usage", "invalid_usage", "disconnect"],
    indirect=True,
)
@pytest.mark.parametrize("member", ["hugin", "codex"])
def test_unknown_outcome_retains_reservation_and_fences_recovery(
    shared_budget, synthetic_upstream, member
):
    """Check unknown outcome retains reservation and fences recovery."""
    gateway = MeteredGateway(shared_budget, synthetic_upstream)
    original = shared_budget.ledger.snapshot()
    with pytest.raises(Exception):
        gateway.exchange(
            member,
            shared_budget.tokens[member],
            "failed-1",
            native_request(member),
        )
    recovered = shared_budget.host.open(shared_budget.spec.run_id)
    recovered.recover(clock=shared_budget.clock)
    state = recovered.snapshot()
    assert state["state"] == "fenced"
    assert state["calls"] == state["unsettled_calls"] == 1
    assert state["exposure_micro_usd"] == 10
    assert (
        state["work_monotonic_deadline"] == original["work_monotonic_deadline"]
    )
    with pytest.raises(RunRefused):
        gateway.exchange(
            "hugin",
            shared_budget.tokens["hugin"],
            "no-retry",
            native_request("hugin"),
        )
    assert len(synthetic_upstream.requests) == 1


@pytest.mark.parametrize(
    "synthetic_upstream", ["truncated_stream", "incomplete"], indirect=True
)
def test_stream_terminal_controls_settlement(shared_budget, synthetic_upstream):
    """Check stream terminal controls settlement."""
    gateway = MeteredGateway(shared_budget, synthetic_upstream)
    if synthetic_upstream.fault == "truncated_stream":
        with pytest.raises(RunRefused):
            gateway.exchange(
                "codex",
                shared_budget.tokens["codex"],
                "stream",
                native_request("codex"),
            )
        assert shared_budget.ledger.snapshot()["unsettled_calls"] == 1
    else:
        gateway.exchange(
            "codex",
            shared_budget.tokens["codex"],
            "stream",
            native_request("codex"),
        )
        assert shared_budget.ledger.snapshot()["unsettled_calls"] == 0
        assert shared_budget.ledger.snapshot()["exposure_micro_usd"] == 5


@pytest.mark.parametrize(
    "fault",
    [
        "bad_token",
        "other_member_token",
        "live_model",
        "unknown_field",
        "output_bool",
        "server_tool",
    ],
)
def test_pre_admission_refusal_has_no_reservation_or_dispatch(
    shared_budget, synthetic_upstream, fault
):
    """Check pre admission refusal has no reservation or dispatch."""
    gateway = MeteredGateway(shared_budget, synthetic_upstream)
    body = native_request("hugin")
    token = shared_budget.tokens["hugin"]
    if fault == "bad_token":
        token = "wrong"
    elif fault == "other_member_token":
        token = shared_budget.tokens["codex"]
    elif fault == "live_model":
        body["model"] = "not-synthetic"
    elif fault == "unknown_field":
        body["provider_url"] = "https://not-used.invalid"
    elif fault == "output_bool":
        body["max_completion_tokens"] = True
    else:
        body["tools"] = [{"type": "web_search"}]
    with pytest.raises(RunRefused):
        gateway.exchange("hugin", token, "refused", body)
    state = shared_budget.ledger.snapshot()
    assert state["calls"] == state["exposure_micro_usd"] == 0
    assert synthetic_upstream.requests == []


def test_concurrent_native_reservations_share_one_atomic_cap(
    shared_budget, synthetic_upstream, monkeypatch
):
    """Check concurrent native reservations share one atomic cap."""
    gateway = MeteredGateway(shared_budget, synthetic_upstream)
    barrier = Barrier(3)
    release = Event()
    original = gateway.relay.provider

    def held(payload, deadline):
        barrier.wait(timeout=5)
        assert release.wait(timeout=5)
        return original(payload, deadline)

    monkeypatch.setattr(gateway.relay, "provider", held)
    with ThreadPoolExecutor(max_workers=2) as workers:
        futures = [
            workers.submit(
                gateway.exchange,
                member,
                shared_budget.tokens[member],
                "parallel-" + member,
                native_request(member),
            )
            for member in ["hugin", "codex"]
        ]
        barrier.wait(timeout=5)
        pending = shared_budget.ledger.snapshot()
        assert (
            pending["exposure_micro_usd"] == 20
            and pending["unsettled_calls"] == 2
        )
        assert synthetic_upstream.requests == []
        release.set()
        for future in futures:
            future.result(timeout=8)
    assert shared_budget.ledger.snapshot()["exposure_micro_usd"] == 10
    assert shared_budget.ledger.snapshot()["unsettled_calls"] == 0


@pytest.mark.parametrize("shared_budget", [10], indirect=True)
def test_cap_race_refuses_second_member_before_either_dispatch(
    shared_budget, synthetic_upstream, monkeypatch
):
    """Check cap race refuses second member before either dispatch."""
    gateway = MeteredGateway(shared_budget, synthetic_upstream)
    entered, release = Event(), Event()
    original = gateway.relay.provider

    def held(payload, deadline):
        entered.set()
        assert release.wait(timeout=5)
        return original(payload, deadline)

    monkeypatch.setattr(gateway.relay, "provider", held)
    with ThreadPoolExecutor(max_workers=1) as workers:
        future = workers.submit(
            gateway.exchange,
            "hugin",
            shared_budget.tokens["hugin"],
            "first",
            native_request("hugin"),
        )
        assert entered.wait(timeout=5)
        with pytest.raises(RunRefused):
            gateway.exchange(
                "codex",
                shared_budget.tokens["codex"],
                "second",
                native_request("codex"),
            )
        release.set()
        with pytest.raises(RunRefused):
            future.result(timeout=8)
    assert synthetic_upstream.requests == []
    assert shared_budget.ledger.snapshot()["calls"] == 1
    assert shared_budget.ledger.snapshot()["exposure_micro_usd"] == 10


def test_lost_reply_after_known_usage_keeps_settlement_and_blocks_retry(
    shared_budget, synthetic_upstream
):
    """Check lost reply after known usage keeps settlement and blocks retry."""
    before = shared_budget.ledger.snapshot()
    with MeteredGateway(
        shared_budget, synthetic_upstream, drop_after_settle=True
    ) as gateway:
        url = gateway.endpoint("hugin").base_url + "/chat/completions"
        with httpx.Client(trust_env=False, timeout=5) as client:
            with pytest.raises(httpx.RemoteProtocolError):
                client.post(
                    url,
                    headers={
                        "Authorization": "Bearer "
                        + shared_budget.tokens["hugin"]
                    },
                    json=native_request("hugin"),
                )
    restored = shared_budget.host.open(shared_budget.spec.run_id)
    restored.recover(clock=shared_budget.clock)
    state = restored.snapshot()
    assert state["state"] == "fenced" and state["unsettled_calls"] == 0
    assert state["calls"] == 1 and state["exposure_micro_usd"] == 5
    assert state["work_monotonic_deadline"] == before["work_monotonic_deadline"]
    assert len(synthetic_upstream.requests) == 1
    with pytest.raises(RunRefused):
        shared_budget.host.submit(shared_budget.spec.run_id, rehearsal=True)


def test_recovery_of_reserved_not_dispatched_attempt_never_resends(
    shared_budget, synthetic_upstream
):
    """Check recovery of reserved not dispatched attempt never resends."""
    before = shared_budget.ledger.snapshot()
    shared_budget.ledger.reserve(
        "pending", "hugin", "a" * 64, clock=shared_budget.clock
    )
    restored = shared_budget.host.open(shared_budget.spec.run_id)
    restored.recover(clock=shared_budget.clock)
    gateway = MeteredGateway(shared_budget, synthetic_upstream)
    with pytest.raises(RunRefused):
        gateway.exchange(
            "codex",
            shared_budget.tokens["codex"],
            "new",
            native_request("codex"),
        )
    assert restored.snapshot()["exposure_micro_usd"] == 10
    assert restored.snapshot()["unsettled_calls"] == 1
    assert (
        restored.snapshot()["work_monotonic_deadline"]
        == before["work_monotonic_deadline"]
    )
    assert not synthetic_upstream.requests


def test_same_id_changed_payload_or_member_cannot_dispatch(
    shared_budget, synthetic_upstream
):
    """Check same id changed payload or member cannot dispatch."""
    gateway = MeteredGateway(shared_budget, synthetic_upstream)
    body = native_request("hugin")
    gateway.exchange("hugin", shared_budget.tokens["hugin"], "immutable", body)
    with pytest.raises(RunRefused):
        gateway.exchange(
            "hugin",
            shared_budget.tokens["hugin"],
            "immutable",
            body | {"temperature": 0},
        )
    with pytest.raises(RunRefused):
        gateway.exchange(
            "codex",
            shared_budget.tokens["codex"],
            "immutable",
            native_request("codex"),
        )
    assert len(synthetic_upstream.requests) == 1
    assert shared_budget.ledger.snapshot()["calls"] == 1


def test_confirmed_usage_reconciliation_never_unfences_or_refunds_conflict(
    shared_budget, synthetic_upstream
):
    """Check confirmed usage reconciliation never unfences or refunds conflict."""
    gateway = MeteredGateway(shared_budget, synthetic_upstream)
    gateway.exchange(
        "hugin", shared_budget.tokens["hugin"], "known", native_request("hugin")
    )
    shared_budget.ledger.fence("Fixture controller lost reply")
    restored = shared_budget.host.open(shared_budget.spec.run_id)
    restored.settle("known", 5)  # Exact confirmed settlement is idempotent.
    assert restored.snapshot()["state"] == "fenced"
    with pytest.raises(RunRefused):
        restored.settle("known", 4)
    assert restored.snapshot()["exposure_micro_usd"] == 10
    assert restored.snapshot()["unsettled_calls"] == 1


def test_original_deadline_never_resets_on_reopen(
    shared_budget, synthetic_upstream
):
    """Check original deadline never resets on reopen."""
    before = shared_budget.ledger.snapshot()
    shared_budget.offset[0] += 121
    assert (
        shared_budget.host.open(shared_budget.spec.run_id).snapshot()[
            "work_monotonic_deadline"
        ]
        == before["work_monotonic_deadline"]
    )
    gateway = MeteredGateway(shared_budget, synthetic_upstream)
    with pytest.raises(RunRefused):
        gateway.exchange(
            "hugin",
            shared_budget.tokens["hugin"],
            "late",
            native_request("hugin"),
        )
    assert shared_budget.ledger.snapshot()["calls"] == 0
    assert synthetic_upstream.requests == []


@pytest.mark.parametrize(
    "dependency", ["check_cli_configuration.py", "native_sse.lark"]
)
def test_changed_transport_policy_bytes_refused_before_admission(
    shared_budget, synthetic_upstream, monkeypatch, dependency
):
    """A changed transitive policy dependency must not reuse a prepared pin."""
    original = Path.read_bytes

    def changed(path):
        if path.name == dependency:
            return b"changed fixture transport policy"
        return original(path)

    monkeypatch.setattr(Path, "read_bytes", changed)
    with pytest.raises(RunRefused, match="package"):
        MeteredGateway(shared_budget, synthetic_upstream)
    assert shared_budget.ledger.snapshot()["calls"] == 0
    assert synthetic_upstream.requests == []
