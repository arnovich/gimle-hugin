"""The private socket preserves actual relay admission and settlement."""

import importlib
import os
import socket
import time

import pytest

from gimle.hugin.integrations.unix_transport import TransportError

from .test_shared_relay import native_request

pytest.importorskip("taskvalet")
UnixRelay = importlib.import_module(".unix_relay", __package__).UnixRelay
MeteredGateway = importlib.import_module(
    ".metered_gateway", __package__
).MeteredGateway
MemberFrontend = importlib.import_module(
    ".unix_relay", __package__
).MemberFrontend


@pytest.mark.parametrize("member", ["hugin", "codex"])
def test_private_exchange_reserves_settles_and_acknowledges(
    shared_budget, synthetic_upstream, member
):
    """Both wire dialects cross AF_UNIX without enabling a core HTTP listener."""
    core = MeteredGateway(shared_budget, synthetic_upstream)
    with UnixRelay(core) as relay:
        assert core.server is None
        with relay.client(member).exchange(
            "one", native_request(member)
        ) as result:
            assert result["body"]
        relay.wait_for_acks(1)
        assert shared_budget.ledger.snapshot()["exposure_micro_usd"] == 5
        assert relay.acknowledged == ["one"]
        with pytest.raises(TransportError):
            with relay.client(member).exchange("one", native_request(member)):
                pytest.fail("Replay admitted")
        assert len(synthetic_upstream.requests) == 1
    assert not relay.path.exists()


@pytest.mark.parametrize("field", ["run", "incarnation", "member", "_token"])
def test_scope_or_capability_mismatch_never_dispatches(
    shared_budget, synthetic_upstream, field
):
    """A same-UID client still needs its exact member capability and scope."""
    with UnixRelay(MeteredGateway(shared_budget, synthetic_upstream)) as relay:
        client = relay.client("hugin")
        setattr(client, field, "wrong")
        with pytest.raises(TransportError):
            with client.exchange("invalid", native_request("hugin")):
                pytest.fail("Wrong scope admitted")
        assert not synthetic_upstream.requests
        assert shared_budget.ledger.snapshot()["calls"] == 0


def test_lost_delivery_keeps_settled_charge_and_fences(
    shared_budget, synthetic_upstream
):
    """The client context sends no acknowledgement after local delivery fails."""
    with UnixRelay(MeteredGateway(shared_budget, synthetic_upstream)) as relay:
        with pytest.raises(ValueError, match="delivery"):
            with relay.client("hugin").exchange(
                "lost", native_request("hugin")
            ):
                raise ValueError("delivery")
        deadline = time.monotonic() + 1
        while shared_budget.ledger.snapshot()["state"] != "fenced":
            assert time.monotonic() < deadline
            time.sleep(0.01)
        recovered = shared_budget.host.open(shared_budget.spec.run_id)
        recovered.recover(clock=shared_budget.clock)
        assert recovered.snapshot()["exposure_micro_usd"] == 5
        assert recovered.snapshot()["unsettled_calls"] == 0


@pytest.mark.parametrize("synthetic_upstream", ["missing_usage"], indirect=True)
def test_unknown_usage_stays_reserved_after_unix_failure(
    shared_budget, synthetic_upstream
):
    """Transport exceptions cannot refund uncertain provider work."""
    with UnixRelay(MeteredGateway(shared_budget, synthetic_upstream)) as relay:
        with pytest.raises(TransportError):
            with relay.client("hugin").exchange(
                "unknown", native_request("hugin")
            ):
                pytest.fail("Unknown usage accepted")
        recovered = shared_budget.host.open(shared_budget.spec.run_id)
        recovered.recover(clock=shared_budget.clock)
        assert recovered.snapshot()["exposure_micro_usd"] == 10
        assert recovered.snapshot()["unsettled_calls"] == 1
        assert recovered.snapshot()["state"] == "fenced"
    with UnixRelay(
        MeteredGateway(shared_budget, synthetic_upstream)
    ) as restarted:
        with pytest.raises(TransportError):
            with restarted.client("hugin").exchange(
                "restart", native_request("hugin")
            ):
                pytest.fail("Transport restart reset uncertain budget")
        assert len(synthetic_upstream.requests) == 1


@pytest.mark.parametrize("partial", [b"", b"POST / HTTP/1.1\r\nHost:"])
def test_frontend_cleanup_interrupts_idle_or_incomplete_headers(
    shared_budget, synthetic_upstream, partial
):
    """Cleanup closes owned accepted sockets before joining their handlers."""
    with UnixRelay(MeteredGateway(shared_budget, synthetic_upstream)) as relay:
        started = time.monotonic()
        with socket.socket() as native:
            with MemberFrontend(relay.client("hugin")) as frontend:
                native.connect(("127.0.0.1", frontend.server.server_port))
                if partial:
                    native.sendall(partial)
                deadline = time.monotonic() + 1
                while True:
                    with frontend.server.active_lock:
                        accepted = bool(frontend.server.active)
                    if accepted:
                        break
                    assert time.monotonic() < deadline
                    time.sleep(0.01)
            native.settimeout(1)
            assert native.recv(1) == b""
        assert time.monotonic() - started < 2
        assert not synthetic_upstream.requests


def test_private_permissions_and_stopped_endpoint_refuse(
    shared_budget, synthetic_upstream
):
    """A permissive or absent endpoint never silently falls back to HTTP."""
    with UnixRelay(MeteredGateway(shared_budget, synthetic_upstream)) as relay:
        client = relay.client("hugin")
        os.chmod(relay.path, 0o666)
        with pytest.raises(TransportError, match="permissions"):
            with client.exchange("permissions", native_request("hugin")):
                pytest.fail("Permissive socket admitted")
        os.chmod(relay.path, 0o600)
        assert not synthetic_upstream.requests
    with pytest.raises(TransportError, match="unavailable"):
        with client.exchange("stopped", native_request("hugin")):
            pytest.fail("Stopped server admitted")
    assert not synthetic_upstream.requests


def test_endpoint_replacement_not_followed_or_deleted(
    shared_budget, synthetic_upstream
):
    """Pinned inode ownership applies both to clients and teardown."""
    with socket.socket(socket.AF_UNIX) as replacement:
        with UnixRelay(
            MeteredGateway(shared_budget, synthetic_upstream)
        ) as relay:
            client = relay.client("hugin")
            original = relay.path.with_name("original.sock")
            relay.path.rename(original)
            replacement.bind(str(relay.path))
            os.chmod(relay.path, 0o600)
            with pytest.raises(TransportError, match="replaced"):
                with client.exchange("replaced", native_request("hugin")):
                    pytest.fail("Replacement followed")
        assert relay.path.exists()
        assert original.exists()
        assert not synthetic_upstream.requests
        relay.path.unlink()
        original.unlink()
        relay.path.parent.rmdir()


def test_bad_peer_uid_refused_before_dispatch(
    shared_budget, synthetic_upstream, monkeypatch
):
    """A failed kernel peer check is fatal, independently of token validity."""
    module = importlib.import_module(".unix_relay", __package__)

    def refuse_peer(connection):
        raise TransportError("Private peer UID refused")

    monkeypatch.setattr(module, "require_owner_peer", refuse_peer)
    with UnixRelay(MeteredGateway(shared_budget, synthetic_upstream)) as relay:
        with pytest.raises(TransportError):
            with relay.client("hugin").exchange(
                "peer", native_request("hugin")
            ):
                pytest.fail("Wrong peer admitted")
        assert not synthetic_upstream.requests


@pytest.mark.parametrize("field", ["version", "operation"])
def test_unknown_version_or_admin_rpc_cannot_dispatch(
    shared_budget, synthetic_upstream, field
):
    """This protocol exposes no reserve, settle, reset or administrative RPC."""
    from gimle.hugin.integrations.unix_transport import (
        VERSION,
        receive_frame,
        send_frame,
    )

    with UnixRelay(MeteredGateway(shared_budget, synthetic_upstream)) as relay:
        with socket.socket(socket.AF_UNIX) as connection:
            connection.connect(str(relay.path))
            message = {
                "version": VERSION,
                "run": relay.run,
                "incarnation": relay.incarnation,
                "member": "hugin",
                "request_id": "wrong-operation",
                "token": shared_budget.tokens["hugin"],
                "body": native_request("hugin"),
                field: "reset-budget",
            }
            deadline = time.monotonic() + 1
            send_frame(connection, message, deadline)
            assert receive_frame(connection, deadline) == {
                "error": "private_relay_refused"
            }
        assert not synthetic_upstream.requests
