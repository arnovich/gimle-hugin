"""A worker attestation alone cannot establish kernel process exit."""

import pytest

pytest.importorskip("taskvalet")


def test_exit_evidence_requires_observed_empty_group(worker_exit_evidence):
    """A populated subtree must fail despite an authenticated empty assertion."""
    from .worker_exit import verify_exit_evidence

    case = worker_exit_evidence
    verify_exit_evidence(**case)
    with pytest.raises(ValueError):
        verify_exit_evidence(**{**case, "group_empty": False})
    with pytest.raises(ValueError):
        verify_exit_evidence(**{**case, "descendant_stopped": False})
    with pytest.raises(ValueError):
        verify_exit_evidence(**{**case, "unrelated_alive": False})


@pytest.mark.parametrize(
    "field", ["worker_id", "lease", "source_sha256", "job_id", "cgroup"]
)
def test_exit_evidence_retains_original_binding(worker_exit_evidence, field):
    """Neither a copied receipt nor a different job may satisfy this exit gate."""
    from copy import deepcopy

    from .worker_exit import verify_exit_evidence

    case = deepcopy(worker_exit_evidence)
    target = (
        case["receipt"]
        if field in {"worker_id", "lease"}
        else case["receipt"]["receipt"]
    )
    target[field] = "different"
    with pytest.raises(ValueError):
        verify_exit_evidence(**case)


def test_bridge_injection_requires_authenticated_original_lease(
    worker_http_case,
):
    """Invalid authentication or a copied lease must cause no privileged action."""
    import httpx

    case = worker_http_case
    observed = []
    case.api.heartbeat_route = case.route
    case.api.heartbeat = lambda: observed.append("authenticated")
    assert httpx.post(case.api.url + case.route, json=case.body).is_error
    assert not observed
    assert case.client.post(
        case.route, json={**case.body, "lease": "0" * 64}
    ).is_error
    assert not observed
    assert case.client.post(case.route, json=case.body).is_success
    assert observed == ["authenticated"]


def test_bridge_caps_partial_connections(worker_http_case):
    """An incomplete body cannot create more than the existing eight handlers."""
    import socket

    from .worker_exit import wait_for

    api = worker_http_case.api
    clients = []
    try:
        wait_for(lambda: not api.server.active)
        for _ in range(8):
            connection = socket.create_connection(
                ("127.0.0.1", api.server.server_port), timeout=1
            )
            connection.sendall(
                (
                    "POST "
                    + worker_http_case.route
                    + " HTTP/1.1\r\nHost: localhost\r\nContent-Length: 1000\r\n\r\n{"
                ).encode()
            )
            clients.append(connection)
        wait_for(lambda: len(api.server.active) == 8)
        extra = socket.create_connection(
            ("127.0.0.1", api.server.server_port), timeout=1
        )
        clients.append(extra)
        try:
            assert extra.recv(1) == b""
        except ConnectionResetError:
            pass
        assert len(api.server.active) <= 8
    finally:
        for connection in clients:
            connection.close()


def test_bridge_absolute_deadline_stops_a_dribbling_body(worker_http_case):
    """Regular partial input cannot renew a connection's original deadline."""
    import socket
    import time

    case = worker_http_case
    connection = socket.create_connection(
        ("127.0.0.1", case.api.server.server_port), timeout=1
    )
    started = time.monotonic()
    try:
        connection.sendall(
            (
                "POST "
                + case.route
                + " HTTP/1.1\r\nHost: localhost\r\nContent-Length: 100000\r\n\r\n{"
            ).encode()
        )
        while time.monotonic() - started < 7:
            try:
                connection.sendall(b" ")
                connection.settimeout(0.2)
                if connection.recv(1) == b"":
                    break
            except (BrokenPipeError, ConnectionResetError):
                break
            except TimeoutError:
                pass
        else:
            pytest.fail(
                "Partial input extended the original connection deadline"
            )
        assert time.monotonic() - started < 7
    finally:
        connection.close()
