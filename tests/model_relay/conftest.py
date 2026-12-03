"""Independent data fixtures; loading these never imports a model client."""

import json
from pathlib import Path

import pytest


@pytest.fixture
def coordination_trial(tmp_path):
    """Keep synthetic API credentials, claims and journals inside one test root."""
    from .coordination import CoordinationTrial

    with CoordinationTrial(tmp_path / "coordination") as trial:
        yield trial


@pytest.fixture
def managed_trial(coordination_trial):
    """Prepare a real host ledger without admitting accounting or starting members."""
    from .managed_coordination import ManagedCoordination

    with ManagedCoordination(coordination_trial) as managed:
        yield managed


@pytest.fixture
def relay_examples() -> dict:
    """Load the explicitly synthetic protocol examples."""
    path = Path(__file__).parent / "fixtures" / "conversations.json"
    return json.loads(path.read_text())


@pytest.fixture
def unrelated_config_error() -> dict:
    """Represent a config-load failure unrelated to a tested invalid field."""
    return {
        "exit": 1,
        "stdout": json.dumps(
            {
                "error": {
                    "data": {
                        "reason": "configLoad",
                        "detail": "Failed to read an unrelated configuration file",
                    }
                }
            }
        ),
    }


@pytest.fixture
def hugin_environment(tmp_path):
    """Create real Hugin storage without loading application packages."""
    from gimle.hugin.agent.environment import Environment
    from gimle.hugin.storage.local import LocalStorage

    return Environment(storage=LocalStorage(str(tmp_path / "storage")))


@pytest.fixture
def fake_provider():
    """Own a bounded localhost fake model endpoint for one test only."""
    from .fake_provider import FakeProvider

    with FakeProvider() as provider:
        yield provider


@pytest.fixture(params=["chat", "responses"])
def native_feedback_body(request):
    """Provide structured native tool results, not ordinary-message markers."""
    from .fake_provider import TOOL_SCHEMA

    tool = {
        "type": "function",
        "name": "fixture_evidence",
        "parameters": TOOL_SCHEMA,
    }
    results = [
        {"error": "fixture_missing", "fixture": True},
        {"receipt": "fixture-receipt-a", "fixture": True},
    ]
    if request.param == "chat":
        messages = [
            {
                "role": "tool",
                "tool_call_id": f"call_fixture_{i}",
                "content": [
                    {"type": "text", "text": f"{key}: {value}"}
                    for key, value in {**result, "is_error": i == 1}.items()
                ],
            }
            for i, result in enumerate(results, 1)
        ]
        return {
            "tools": [{"type": "function", "function": tool}],
            "messages": messages,
        }
    return {
        "tools": [
            {"type": "namespace", "name": "mcp__fixture", "tools": [tool]}
        ],
        "input": [
            {
                "type": "function_call_output",
                "call_id": f"call_fixture_{i}",
                "output": [{"type": "input_text", "text": json.dumps(result)}],
            }
            for i, result in enumerate(results, 1)
        ],
    }


@pytest.fixture
def shared_budget(tmp_path, request):
    """Prepare the real Taskvalet ledger for two wholly synthetic members."""
    import time
    from types import SimpleNamespace

    from taskvalet.swarm_host.costs import SYNTHETIC_COST_BOUND_SHA256
    from taskvalet.swarm_host.manager import HostRuns
    from taskvalet.swarm_run import ClockReading, RunSpec

    from .metered_gateway import fixture_package_digest

    offset = [0.0]

    def clock():
        return ClockReading(
            "task004-test-boot",
            time.monotonic() + offset[0],
            time.time() + offset[0],
        )

    members = []
    for name, runtime in [("hugin", "hugin"), ("codex", "coding")]:
        members.append(
            {
                "name": name,
                "runtime": runtime,
                "preset": "researcher",
                "preset_sha256": "a" * 64,
                "journal_ref": "synthetic-" + name,
                "binding": {
                    "project": "fixture",
                    "task": "synthetic-" + name,
                    "actor": "fixture/" + name,
                    "claim": "synthetic-claim",
                    "assignment": "synthetic-" + name,
                    "problem": "fixture",
                    "problem_version": 1,
                },
                "model": "synthetic-only",
                "cost_bound_sha256": SYNTHETIC_COST_BOUND_SHA256,
                "max_calls": 3,
                "max_call_micro_usd": 10,
                "max_request_bytes": 1_000_000,
                "max_output_tokens": 128,
                "max_jobs": 0,
                "job_seconds": 1,
                "job_memory_mib": 128,
            }
        )
    spec = RunSpec.model_validate_json(
        json.dumps(
            {
                "format": "taskvalet.swarm-run/v1",
                "run_id": "task004-offline-native",
                "package_sha256": fixture_package_digest(),
                "budget_micro_usd": getattr(request, "param", 40),
                "work_seconds": 120,
                "cleanup_seconds": 150,
                "members": members,
            }
        )
    )
    host = HostRuns(tmp_path / "canonical-host", clock=clock)
    ledger = host.prepare(spec)
    host.submit(spec.run_id, rehearsal=True)
    return SimpleNamespace(
        host=host,
        ledger=ledger,
        spec=spec,
        clock=clock,
        offset=offset,
        tokens={"hugin": "h" * 40, "codex": "c" * 40},
    )


@pytest.fixture
def synthetic_upstream(request):
    """Serve only the fixed-charge synthetic model, with optional injected faults."""
    from .fake_provider import FakeProvider

    with FakeProvider(
        model="synthetic-only", fault=getattr(request, "param", None)
    ) as provider:
        yield provider


@pytest.fixture(params=["hugin", "codex"])
def native_terminal_record(request):
    """Construct native terminal bytes without opening a listener."""
    from types import SimpleNamespace

    from .fake_provider import FakeProvider

    provider = FakeProvider.__new__(FakeProvider)
    provider.model = "synthetic-only"
    if request.param == "hugin":
        value = provider.chat(
            1, {"name": "fixture_evidence", "namespace": None}
        )

        def encode():
            return json.dumps(value).encode()

    else:
        events = provider.responses(
            1, {"name": "fixture_evidence", "namespace": "mcp__fixture"}
        )
        for number, event in enumerate(events):
            event["sequence_number"] = number
        value = events[-1]["response"]

        def encode():
            return "".join(
                "event: " + e["type"] + "\ndata: " + json.dumps(e) + "\n\n"
                for e in events
            ).encode()

    return SimpleNamespace(member=request.param, value=value, encode=encode)


@pytest.fixture
def open_frame() -> dict:
    """Return a synthetic capability, never an issued Taskvalet credential."""
    return {
        "type": "open",
        "protocol": "taskvalet.model-relay/2",
        "run_digest": "a" * 64,
        "member": "producer",
        "capability": "fixture-only-not-issued-credential",
        "client_nonce": "fixture-request-1",
        "dialect": "openai-responses/fixture-v1",
        "schema_sha256": "b" * 64,
        "body": {},
    }


@pytest.fixture
def response_frames() -> list[dict]:
    """Return host-envelope examples without making settlement authoritative."""
    return [
        {
            "type": "accepted",
            "attempt_id": "host-attempt-1",
            "payload_sha256": "c" * 64,
            "reserved_micro_usd": 1000,
            "deadline_ms": 10000,
        },
        {
            "type": "event",
            "attempt_id": "host-attempt-1",
            "sequence": 1,
            "payload": {"type": "response.created"},
        },
        {
            "type": "terminal",
            "attempt_id": "host-attempt-1",
            "last_sequence": 1,
            "status": "incomplete",
            "result": {},
            "usage_valid": False,
            "settled": False,
            "receipt_sha256": "d" * 64,
        },
    ]


@pytest.fixture
def socket_pair():
    """Own and close both ends of each local framed transport test."""
    import socket
    from contextlib import contextmanager

    @contextmanager
    def pair():
        sender, receiver = socket.socketpair()
        try:
            yield sender, receiver
        finally:
            sender.close()
            receiver.close()

    return pair


@pytest.fixture(params=["http", "unix"])
def native_gateway(request):
    """Exercise the same native engines over direct and private-Unix paths."""
    from contextlib import ExitStack, contextmanager
    from types import SimpleNamespace

    from .metered_gateway import MeteredGateway
    from .unix_relay import UnixRelay, member_frontend

    @contextmanager
    def gateway(budget, upstream):
        with ExitStack() as stack:
            core = MeteredGateway(budget, upstream)
            if request.param == "http":
                stack.enter_context(core)
                endpoint = core.endpoint
                tokens = budget.tokens
                relay = None
            else:
                relay = stack.enter_context(UnixRelay(core))
                frontends = {
                    member: stack.enter_context(member_frontend(relay, member))
                    for member in budget.tokens
                }

                def endpoint(member):
                    return frontends[member].endpoint()

                tokens = {
                    member: frontend.token
                    for member, frontend in frontends.items()
                }
                assert core.server is None
            yield SimpleNamespace(
                endpoint=endpoint,
                native_tokens=tokens,
                observations=core.observations,
                unix=relay,
            )

    return gateway


@pytest.fixture
def review_stop_events():
    """Return a strict synthetic CLI stop trace with no authority-bearing data."""
    url = "http://127.0.0.1:12345/members/coding/v1"
    message = (
        "unexpected status 503 Service Unavailable: private relay refused, url: "
        + url
        + "/responses"
    )
    return url, [
        {"type": "thread.started", "thread_id": "fixture"},
        {"type": "turn.started"},
        {
            "type": "item.completed",
            "item": {
                "type": "mcp_tool_call",
                "tool": "taskvalet_result",
                "arguments": {"task": "exact-task"},
                "status": "completed",
                "error": None,
            },
        },
        {"type": "error", "message": message},
        {"type": "turn.failed", "error": {"message": message}},
    ]


@pytest.fixture
def candidate_inputs(tmp_path):
    """Use explicit local wheel paths when available, otherwise clearly inert test bytes."""
    import os

    inputs = {}
    for role, variable in (
        ("hugin_wheel", "TASK004_HUGIN_WHEEL"),
        ("taskvalet_wheel", "TASK004_TASKVALET_WHEEL"),
    ):
        configured = os.environ.get(variable)
        if configured:
            inputs[role] = Path(configured)
        else:
            path = tmp_path / (role + ".fixture")
            path.write_bytes(b"Inert package fixture; not a runtime wheel.\n")
            inputs[role] = path
    return inputs


@pytest.fixture(params=["context", "process"])
def native_service_host(request, tmp_path):
    """Exercise the same bootstrap in-process and as its exact service command."""
    import json
    import os
    import selectors
    import subprocess
    import sys
    from contextlib import contextmanager
    from dataclasses import asdict
    from types import SimpleNamespace

    @contextmanager
    def serve(config):
        from taskvalet.swarm_host.native_bootstrap import NativeService

        if request.param == "context":
            with NativeService(config) as service:
                yield service.frontend
            return
        credentials = tmp_path / "service-credentials"
        credentials.mkdir(mode=0o700)
        path = credentials / "member.json"
        path.write_text(json.dumps(asdict(config)))
        path.chmod(0o600)
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.endswith(("_API_KEY", "_TOKEN"))
        }
        env["CREDENTIALS_DIRECTORY"] = str(credentials)
        process = subprocess.Popen(
            [sys.executable, "-m", "taskvalet.swarm_host.native_bootstrap"],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                assert selector.select(
                    timeout=7
                ), "Service startup exceeded bound"
            line = process.stdout.readline()
            receipt = json.loads(line)
            assert set(receipt) == {"member", "spec_sha256", "port"}
            assert receipt["member"] == config.expected["member"]
            assert receipt["spec_sha256"] == config.expected["spec_sha256"]
            assert not any(
                token in line
                for token in (
                    config.model_token,
                    config.tool_token,
                    config.model_capability,
                    config.broker_capability,
                )
            )
            server = SimpleNamespace(server_port=receipt["port"])
            base = f"http://127.0.0.1:{server.server_port}/members/{receipt['member']}"
            yield SimpleNamespace(
                endpoint=lambda: SimpleNamespace(
                    base_url=base + "/v1", server=server
                ),
                tools_url=base + "/tools",
            )
            process.terminate()
            assert process.wait(timeout=3) == 0
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=3)
            process.stdout.close()
            process.stderr.close()

    return serve


@pytest.fixture
def split_candidate_inputs(candidate_inputs, tmp_path):
    """Use explicit inert worker-wheel bytes; integrity is not installation evidence."""
    result = dict(candidate_inputs)
    for role in ("glitnir_core_wheel", "glitnir_worker_wheel"):
        path = tmp_path / (role + ".whl")
        path.write_bytes(
            ("Synthetic wheel input only: " + role + "\n").encode()
        )
        result[role] = path
    return result
