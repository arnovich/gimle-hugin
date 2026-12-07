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
def managed_trial(request):
    """Prepare a real host ledger without admitting accounting or starting members."""
    from .managed_coordination import ManagedCoordination

    trial = request.getfixturevalue(
        {"tls": "tls_trial", "routed": "routed_trial"}.get(
            getattr(request, "param", None), "coordination_trial"
        )
    )
    with ManagedCoordination(trial) as managed:
        yield managed


@pytest.fixture
def tls_trial(tmp_path):
    """Use a separate local TLS API process with only synthetic project authority."""
    from .coordination import CoordinationTrial
    from .tls_fixture import TLSFixture

    with CoordinationTrial(
        tmp_path / "tls-trial", fixture_factory=TLSFixture
    ) as trial:
        yield trial


@pytest.fixture
def heartbeat_case(tmp_path):
    """One private mutable heartbeat with no server, actor or model authority."""
    import time
    from types import SimpleNamespace

    from taskvalet.swarm_host.notebook_profile import save_private

    root = tmp_path / "control"
    (root / "api-route").mkdir(mode=0o700, parents=True)
    root.chmod(0o700)
    path = root / "api-route/heartbeat.json"
    value = {
        "owner_sha256": "a" * 64,
        "scope_sha256": "b" * 64,
        "monotonic": time.monotonic(),
        "wall": time.time(),
    }
    save_private(path, value)
    return SimpleNamespace(
        root=root,
        path=path,
        value=value,
        owner=value["owner_sha256"],
        scope=value["scope_sha256"],
    )


@pytest.fixture
def routed_trial(request):
    """Use a supervisor-owned API with private Unix-to-pinned-TLS routing."""
    import shutil
    import tempfile

    from .coordination import CoordinationTrial
    from .routed_tls_fixture import RoutedTLSFixture

    root = Path(tempfile.mkdtemp(prefix="rt-", dir="/private/tmp"))
    request.addfinalizer(lambda: shutil.rmtree(root))
    from functools import partial

    with CoordinationTrial(
        root / "trial",
        fixture_factory=partial(
            RoutedTLSFixture, route_seconds=getattr(request, "param", 120)
        ),
    ) as trial:
        yield trial
        if hasattr(trial, "finish_request"):
            context, result = trial.finish_request
            completion = trial.fixture.route_owner.finish(context, result)
            assert completion["complete"] and not completion["host_qualified"]
            from .shared_linux_attachment import _exclusive_json

            _exclusive_json(trial.root / "control-completion.json", completion)


@pytest.fixture
def tls_managed_trial(tls_trial):
    """Keep the same managed contract while all fixture API clients use real TLS."""
    from .managed_coordination import ManagedCoordination

    with ManagedCoordination(tls_trial) as managed:
        yield managed


@pytest.fixture
def tls_pool_case(tls_trial):
    """One actual TLS runner registration and synthetic execution without host launch."""
    from types import SimpleNamespace
    from uuid import uuid4

    from taskvalet.pool_models import MixedPoolProfile

    f = tls_trial.fixture
    key = f.auth.issue(None, [f.project], role="compute_runner")
    client = f.client(key)
    runner, session = str(uuid4()), str(uuid4())
    profile = MixedPoolProfile(
        kind="mixed-swarm/v1",
        mode="offline-rehearsal/v1",
        name="tls-pool",
        project=f.project,
        mapping_sha256="1" * 64,
        preparation_sha256="2" * 64,
        candidate_sha256="3" * 64,
        run_spec_sha256="4" * 64,
        member_policies={name: "5" * 64 for name in tls_trial.roles},
        max_seconds=60,
    )
    prefix = f.prefix + "/compute"
    response = client.post(
        prefix + "/pool-runners",
        json={
            "runner_id": runner,
            "session_id": session,
            "host_id": "6" * 64,
            "name": "fixture",
            "profiles": [profile.model_dump(mode="json")],
        },
    )
    response.raise_for_status()
    response = f.owner.post(
        prefix + "/pools",
        json={
            "request_id": str(uuid4()),
            "runner_id": runner,
            "profile_sha256": profile.public()["sha256"],
            "seconds": 60,
        },
    )
    response.raise_for_status()
    view = response.json()
    path = prefix + f"/pool-runners/{runner}/executions/{view['id']}"
    body = {
        "request_id": str(uuid4()),
        "session_id": session,
        "expected_revision": view["revision"],
        "profile_sha256": profile.public()["sha256"],
    }
    return SimpleNamespace(
        fixture=f,
        client=client,
        key=key,
        runner=runner,
        session=session,
        profile=profile,
        execution=view,
        path=path,
        dispatch=body,
    )


@pytest.fixture
def tls_child_context(request, tmp_path):
    """Pin one original synthetic member for separate submit/cancel processes."""
    from uuid import uuid4

    from taskvalet.swarm_host.notebook_profile import save_private

    managed = request.getfixturevalue(
        "managed_trial"
        if getattr(request, "param", None) == "routed"
        else "tls_managed_trial"
    )
    transport = None
    if getattr(request, "param", None) == "routed":
        from .shared_tls_attachment import transport_descriptor

        transport = transport_descriptor(managed.trial.fixture, managed.budget)
    managed.admit()
    role = "a_hugin"
    actor = managed.trial.bindings[role].actor
    key = tmp_path / "agent-key.json"
    save_private(key, managed.trial.fixture.credentials_by_actor[actor])
    context = tmp_path / "child-context.json"
    value = {
        "ledger": str(managed.budget.ledger._directory),
        "spec_sha256": managed.budget.spec.digest,
        "boot": managed.status()["boot"],
        "member": role,
        "tokens": managed.budget.tokens,
        "credential": str(key),
        "journal": str(managed.trial.participants[role]._path),
        "ca_file": str(managed.trial.fixture.ca_file),
        "ca_sha256": managed.trial.fixture.ca_sha256,
        "request_id": str(uuid4()),
        "source": managed.trial.sources[role],
        "result": str(tmp_path / "child-result.json"),
    }
    if transport is not None:
        value["transport"] = transport
    save_private(context, value)
    return managed, context, value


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


@pytest.fixture
def native_runtime_member(tmp_path, monkeypatch):
    """Run the reusable entry with synthetic capabilities; Mac sandbox is not Linux proof."""
    import json
    import subprocess
    import sys
    from contextlib import ExitStack
    from pathlib import Path

    from .check_cli_configuration import BINARY, policy

    def run(config, workspace, port):
        from taskvalet.swarm_host.native_runtime import run_coding, run_hugin

        if config.member.runtime == "hugin":
            return run_hugin(config, workspace)
        credentials = tmp_path / "runtime-credentials"
        credentials.mkdir(mode=0o700)
        path = credentials / "member.json"
        path.write_text(config.model_dump_json())
        path.chmod(0o600)
        original = subprocess.Popen
        rules = policy(BINARY).replace("(deny process-fork)", "")
        # Permit only this interpreter/environment, including its uv installation alias.
        roots = {
            Path(sys.prefix),
            Path(sys.base_prefix),
            Path(sys._base_executable).parent.parent,
        }
        roots |= {p.resolve() for p in roots}
        for path in roots:
            rules += (
                " (allow file-read* file-test-existence (subpath "
                + json.dumps(str(path))
                + "))"
            )
            for parent in path.parents:
                rules += (
                    " (allow file-read-metadata file-test-existence (literal "
                    + json.dumps(str(parent))
                    + "))"
                )
        for path in {Path(sys.executable), Path(sys.executable).resolve()}:
            rules += (
                " (allow process-exec (literal " + json.dumps(str(path)) + "))"
            )
        rules += (
            " (allow file-write* (subpath " + json.dumps(str(workspace)) + "))"
        )
        rules += f' (allow network-outbound (remote ip "localhost:{port}"))'
        from taskvalet.swarm_host.native_runtime import entry_command

        requests = [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2024-11-05"},
            },
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        ]
        # Prove this exact helper can start and discover granted tools before any model request.
        probe = subprocess.run(
            [
                "/usr/bin/sandbox-exec",
                "-p",
                rules,
                *entry_command(
                    sys.executable, config.site_packages, "native_mcp"
                ),
            ],
            input="".join(json.dumps(r) + "\n" for r in requests),
            text=True,
            capture_output=True,
            timeout=10,
            cwd=workspace,
            env={
                "PATH": "/usr/bin:/bin",
                "CREDENTIALS_DIRECTORY": str(credentials),
                "TASKVALET_RUNTIME_WORKSPACE": str(workspace),
            },
        )
        assert probe.returncode == 0, probe.stderr[-2000:]
        results = [json.loads(line) for line in probe.stdout.splitlines()]
        assert any(r.get("id") == 2 and r["result"]["tools"] for r in results)
        with ExitStack() as capture, monkeypatch.context() as patch:
            output = capture.enter_context(
                (workspace / "native-output.log").open("wb")
            )
            errors = capture.enter_context(
                (workspace / "native-errors.log").open("wb")
            )
            (workspace / "native-output.log").chmod(0o600)
            (workspace / "native-errors.log").chmod(0o600)

            def launcher(arguments, **kwargs):
                assert arguments[0] == str(BINARY)
                kwargs.update(stdout=output, stderr=errors)
                return original(
                    ["/usr/bin/sandbox-exec", "-p", rules, *arguments], **kwargs
                )

            patch.setattr(subprocess, "Popen", launcher)
            return run_coding(config, workspace, credentials)

    return run


@pytest.fixture
def native_request_capture(tmp_path, monkeypatch):
    """Keep bounded synthetic bodies only, with no headers, keys or live provider."""
    import json

    def capture(provider):
        validate = provider.validate

        def observe(body, turn):
            raw = json.dumps(body).encode()
            assert len(raw) <= 1000000
            path = tmp_path / (
                "synthetic-native-request-" + str(turn) + ".json"
            )
            path.write_bytes(raw)
            path.chmod(0o600)
            try:
                return validate(body, turn)
            except Exception as error:
                status = tmp_path / "synthetic-provider-error.txt"
                status.write_text(type(error).__name__ + ": " + str(error))
                status.chmod(0o600)
                raise

        monkeypatch.setattr(provider, "validate", observe)

    return capture


@pytest.fixture
def linux_witness_case(monkeypatch):
    """Use explicit synthetic process identities, never a guardian qualification."""
    from types import SimpleNamespace
    from uuid import uuid4

    from . import linux_native

    starts = {201: "relay-start", 202: "guardian-start"}
    states = {
        "relay.service": {"ActiveState": "active", "MainPID": "201"},
        "guardian.service": {"ActiveState": "active", "MainPID": "202"},
    }
    scope = {
        "relay_run": "synthetic-test-scope",
        "relay_incarnation": str(uuid4()),
        "guardian_incarnation": str(uuid4()),
    }
    monkeypatch.setattr(linux_native, "process_identity", starts.get)
    witness = linux_native.ServiceWitness(
        SimpleNamespace(properties=lambda unit: states[unit]),
        {
            "relay.service": (201, "relay-start"),
            "guardian.service": (202, "guardian-start"),
        },
        scope,
    )
    return SimpleNamespace(
        witness=witness, scope=scope, starts=starts, states=states
    )


@pytest.fixture
def private_relay_path():
    """Keep the explicit Unix endpoint within the platform's socket path bound."""
    import tempfile
    from pathlib import Path

    with tempfile.TemporaryDirectory(
        prefix="t004-p-",
        dir=(
            "/private/tmp" if __import__("sys").platform == "darwin" else "/tmp"
        ),
    ) as directory:
        path = Path(directory)
        path.chmod(0o700)
        yield path / "model.sock"


@pytest.fixture
def remote_trial_case(private_relay_path):
    """Use the real bounded IPC parser and controller state callback."""
    from types import SimpleNamespace

    from taskvalet.swarm_host.ipc import Endpoint

    from .linux_native import LinuxNativeController
    from .linux_native_relay import RemoteTrial

    member = SimpleNamespace(
        calls=[], definitions=lambda: [{"name": "fixture-tool"}]
    )
    owner = SimpleNamespace(
        shared=None,
        rpc_token="fixture-private-state-capability",
        trial=SimpleNamespace(
            roles={"a_hugin": ("hugin", "researcher")},
            members={"a_hugin": member},
        ),
        budget=SimpleNamespace(
            ledger=SimpleNamespace(require_work=lambda **kwargs: None),
            clock=lambda: None,
        ),
    )
    with Endpoint(
        private_relay_path,
        lambda envelope: LinuxNativeController.state_message(owner, envelope),
    ):
        yield RemoteTrial(
            {
                "state_socket": str(private_relay_path),
                "state_token": owner.rpc_token,
            },
            "a_hugin",
        )


@pytest.fixture
def shared_deadline_trial(private_relay_path, managed_trial):
    """Use actual coordination planning through authenticated private IPC."""
    from types import SimpleNamespace

    from taskvalet.swarm_host.ipc import Endpoint

    from .linux_native import LinuxNativeController
    from .linux_native_relay import RemoteTrial

    managed_trial.admit()
    owner = SimpleNamespace(
        shared=None,
        rpc_token="fixture-private-state-capability",
        trial=managed_trial.trial,
        budget=managed_trial.budget,
    )
    with Endpoint(
        private_relay_path,
        lambda envelope: LinuxNativeController.state_message(owner, envelope),
    ):
        yield RemoteTrial(
            {
                "state_socket": str(private_relay_path),
                "state_token": owner.rpc_token,
                "scenario": "deadline",
                "shared_context": {"fixture": True},
                "spec": managed_trial.budget.spec.model_dump(mode="json"),
            },
            "a_hugin",
        )


@pytest.fixture
def fault_evidence_case(request):
    """Provide clearly synthetic receipts for fault-assertion unit tests."""
    from types import SimpleNamespace

    scenario = request.param
    trigger = {
        "deadline": "work_deadline",
        "uncertain": "fenced",
        "cancel": "cancelled",
        "controller-loss": "controller_lost",
    }[scenario]
    ledger = {
        "calls": 1,
        "exposure_micro_usd": 5,
        "unsettled_calls": 0,
        "spec_sha256": "a" * 64,
        "work_monotonic_deadline": 10.0,
    }
    return SimpleNamespace(
        scenario=scenario,
        cleanup={"trigger": {"reason": trigger, "at": {"monotonic": 12.0}}},
        snapshot=ledger,
        holding={
            "pid": 123,
            "start": "synthetic-start",
            "armed_monotonic": 2.0,
            "deadline": 10.0,
        },
        injection={"kind": scenario, "confirmed": True},
        uncertain={
            "phase": "fenced_after_settlement",
            "ledger": dict(ledger),
            "spec_sha256": "a" * 64,
        },
    )


@pytest.fixture
def kernel_net_dev(tmp_path):
    """Provide the public kernel network-interface file shape without netlink."""
    path = tmp_path / "net-dev"
    path.write_text(
        "Inter-| Receive | Transmit\n face |bytes packets|bytes packets\n lo: 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0\n"
    )
    return path


@pytest.fixture
def linux_preparation_case(managed_trial, tmp_path, monkeypatch):
    """Use explicit fake host acknowledgements to test the pre-dispatch boundary."""
    import json
    import os
    import sys
    from types import SimpleNamespace
    from uuid import uuid4

    from . import linux_native

    managed_trial.admit()
    budget = managed_trial.budget
    role = "a_hugin"
    policy = next(m for m in budget.spec.members if m.name == role)
    scope = {
        "member": role,
        "spec_sha256": budget.spec.digest,
        "dialect": "hugin",
        "model": policy.model,
        "max_request_bytes": policy.max_request_bytes,
        "max_output_tokens": policy.max_output_tokens,
        "relay_run": "fixture-ready",
        "relay_incarnation": str(uuid4()),
        "guardian_incarnation": str(uuid4()),
    }
    checks = {
        key: True
        for key in (
            "ipv6_blocked",
            "direct_ip_blocked",
            "private_hidden",
            "relay_hidden",
            "relay_connect_blocked",
            "credential_loaded",
            "tool_bridge_ready",
            "distinct_network_namespace",
            "loopback_only",
            "host_listener_blocked",
        )
    }
    owner = linux_native.LinuxNativeController.__new__(
        linux_native.LinuxNativeController
    )
    owner.trial, owner.budget, owner.scenario = (
        managed_trial.trial,
        budget,
        "readiness",
    )
    owner.private = tmp_path / "private"
    owner.private.mkdir()
    owner.relay_dir = tmp_path / "relay"
    owner.relay_dir.mkdir()
    owner.canary_port = 43192
    owner.bindings = {
        role: SimpleNamespace(
            frontend=SimpleNamespace(
                root=str(tmp_path / "front-root"), python=sys.executable
            ),
            runtime=SimpleNamespace(
                root=str(tmp_path / "runtime-root"), python=sys.executable
            ),
        )
    }
    owner.broker = SimpleNamespace(dispatch=lambda *args: dict(scope))
    starts = []

    def start(label, args, properties, *, seconds):
        starts.append(label)
        output = next(
            p.split("=", 1)[1][5:]
            for p in properties
            if p.startswith("StandardOutput=file:")
        )
        Path(output).write_text(
            json.dumps(
                checks if label.startswith("probe-") else {"port": 43191}
            )
        )
        return label, True

    owner.linux = SimpleNamespace(
        start=start,
        properties=lambda unit: {"MainPID": "0", "ActiveState": "inactive"},
    )
    monkeypatch.setattr(linux_native, "inspect_root", lambda root: None)
    monkeypatch.setattr(linux_native, "unix_reachable", lambda path: True)
    original = os.readlink
    monkeypatch.setattr(
        os,
        "readlink",
        lambda path, *args, **kwargs: (
            "fixture-net"
            if str(path) == "/proc/self/ns/net"
            else original(path, *args, **kwargs)
        ),
    )
    return SimpleNamespace(owner=owner, starts=starts)


@pytest.fixture
def worker_exit_evidence():
    """Provide public synthetic receipt metadata for the evidence verifier."""
    job = {"id": "fixture-job", "request": {"source_sha256": "a" * 64}}
    binding = {"worker_id": "fixture-worker", "lease": "fixture-lease"}
    group = "/sys/fs/cgroup/fixture/job-fixture-job"
    return {
        "job": job,
        "binding": binding,
        "group": group,
        "receipt": {
            **binding,
            "receipt": {
                "format": "glitnir.worker-exit/v1",
                "method": "linux-cgroup-v2",
                "job_id": job["id"],
                "source_sha256": "a" * 64,
                "cgroup": group,
                "empty": True,
            },
        },
        "group_empty": True,
        "descendant_stopped": True,
        "unrelated_alive": True,
    }


@pytest.fixture
def worker_http_case(tmp_path):
    """Use native authentication and leases on an isolated loopback API bridge."""
    from contextlib import ExitStack
    from types import SimpleNamespace
    from uuid import uuid4

    import httpx
    from taskvalet.compute import JobRequest
    from taskvalet.swarm_conformance import _Fixture

    from .worker_exit import LocalAPI

    with ExitStack() as stack:
        fixture = _Fixture(tmp_path, "exitwire", stack)
        api = LocalAPI(fixture, stack)
        credential = fixture.auth.issue(
            None, [fixture.project], role="compute_worker"
        )
        client = stack.enter_context(
            httpx.Client(
                base_url=api.url,
                headers={"Authorization": "Bearer " + credential["token"]},
            )
        )
        worker = str(uuid4())
        response = client.post(
            fixture.prefix + "/compute/workers",
            json={
                "worker_id": worker,
                "environment": fixture.binding.environment,
                "checker_sha256": fixture.binding.checker_sha256,
                "max_seconds": 60,
                "max_memory_mb": 4096,
            },
        )
        assert response.is_success
        import hashlib

        source = "theorem sample : True := by trivial\n"
        job = fixture.queue.submit(
            fixture.project,
            "fixture-client",
            JobRequest.model_validate(
                {
                    "request_id": str(uuid4()),
                    "kind": "glitnir.check/v1",
                    "environment": fixture.binding.environment,
                    "checker_sha256": fixture.binding.checker_sha256,
                    "context_sha256": fixture.binding.context_sha256,
                    "source": source,
                    "source_sha256": hashlib.sha256(
                        source.encode()
                    ).hexdigest(),
                    "path": fixture.binding.path,
                    "timeout_seconds": 60,
                    "memory_mb": 4096,
                }
            ),
        )
        lease = client.post(
            fixture.prefix + f"/compute/workers/{worker}/claim", json={}
        ).json()["lease"]
        yield SimpleNamespace(
            api=api,
            client=client,
            route=fixture.prefix + f"/compute/jobs/{job['id']}/heartbeat",
            body={"worker_id": worker, "lease": lease},
        )


@pytest.fixture
def ssh_binding_case():
    """Use explicit synthetic public SSH-binding pins, never a real destination."""
    return (
        {
            "host_id": "1" * 64,
            "runner_id": "11111111-1111-4111-8111-111111111111",
            "config_sha256": "2" * 64,
        },
        {
            "host_id": "3" * 64,
            "runner_id": "22222222-2222-4222-8222-222222222222",
            "config_sha256": "4" * 64,
        },
    )


@pytest.fixture
def corrupt_recovery_stack(managed_trial, tmp_path):
    """Corrupt a copy of the real ledger and retain all teardown callbacks."""
    import shutil
    from contextlib import ExitStack
    from types import SimpleNamespace

    from taskvalet.swarm_run import RunLedger

    directory = tmp_path / "corrupt-ledger"
    shutil.copytree(managed_trial.budget.ledger._directory, directory)
    ledger = RunLedger(directory)
    observed = []
    stack = ExitStack()
    stack.callback(lambda: observed.append("remaining_teardown_completed"))
    stack.callback(ledger.cancel)
    with ledger._path.open("r+b") as stream:
        stream.write(b"INVALID-SQLITE!!")
    return SimpleNamespace(stack=stack, observed=observed, path=ledger._path)


@pytest.fixture
def mixed_ssh_profile(managed_trial, ssh_binding_case):
    """Use a schema-only synthetic descriptor, never installed-host evidence."""
    from taskvalet.swarm_host.mixed_ssh_profile import MixedSSHProfile

    budget = managed_trial.budget
    snapshot = budget.ledger.snapshot()
    document = {
        "format": "taskvalet.mixed-ssh-profile/v1",
        "execution": {
            "ssh": ssh_binding_case[0],
            "session": {"session_id": "33333333-3333-4333-8333-333333333333"},
            "execution_id": "44444444-4444-4444-8444-444444444444",
            "boot": snapshot["boot"],
        },
        "host_state_root": str(budget.host.root),
        "service_preparation_root": "/var/lib/fixture/native-services",
        "bundle_root": "/var/lib/fixture/native-bundle",
        "preparation_sha256": "a" * 64,
        "candidate_sha256": "b" * 64,
        "spec": budget.spec.model_dump(mode="json"),
        "lifetime": {
            key: value
            for key, value in snapshot.items()
            if key == "boot" or key.endswith("_deadline")
        },
        "member_policies": {
            member.name: "c" * 64 for member in budget.spec.members
        },
    }
    import json

    return MixedSSHProfile.model_validate_json(json.dumps(document))


@pytest.fixture
def shared_driver_context(mixed_ssh_profile, tmp_path, monkeypatch):
    """Schema-only original context; authenticated API admission is tested separately."""
    from taskvalet.pool_models import MixedPoolProfile
    from taskvalet.swarm_host.inventory import digest

    origin = mixed_ssh_profile
    from taskvalet import lean_pool

    monkeypatch.setattr(
        lean_pool, "host_identity", lambda: origin.execution.ssh.host_id
    )
    catalog = MixedPoolProfile(
        kind="mixed-swarm/v1",
        mode="offline-rehearsal/v1",
        name="fixture",
        project=origin.spec.members[0].binding.project,
        mapping_sha256="e" * 64,
        preparation_sha256=origin.preparation_sha256,
        candidate_sha256=origin.candidate_sha256,
        run_spec_sha256=origin.spec.digest,
        member_policies=origin.member_policies,
        max_seconds=origin.spec.work_seconds,
    )
    directory = tmp_path / "driver"
    directory.mkdir(mode=0o700)
    value = {
        "format": "taskvalet.mixed-driver-context/v1",
        "execution_id": str(origin.execution.execution_id),
        "project": catalog.project,
        "origin": origin.model_dump(mode="json"),
        "dispatch": {
            "execution_id": str(origin.execution.execution_id),
            "runner_id": str(origin.execution.ssh.runner_id),
            "session_id": str(origin.execution.session.session_id),
            "request_id": "55555555-5555-4555-8555-555555555555",
            "profile_sha256": catalog.public()["sha256"],
            "project": catalog.project,
            "revision": 1,
            "deadline": origin.lifetime.work_wall_deadline,
        },
        "services": origin.service_preparation_root,
        "bundle": origin.bundle_root,
        "directory": str(directory),
        "work_wall_deadline": origin.lifetime.work_wall_deadline,
        "work_monotonic_deadline": origin.lifetime.work_monotonic_deadline,
        "units": catalog.unit_slots(),
        "catalog": catalog.public(),
    }
    return {**value, "sha256": digest(value)}


@pytest.fixture
def shared_archive_case(managed_trial, shared_driver_context):
    """Pin one unused original private attachment before shared admission."""
    from types import SimpleNamespace

    from .shared_linux_attachment import export_attachment

    path = Path(shared_driver_context["directory"]) / "attachment.json"
    pin = export_attachment(
        managed_trial.trial, managed_trial.budget, None, path
    )
    return SimpleNamespace(
        managed=managed_trial,
        context=shared_driver_context,
        path=path,
        pin=pin,
        reference={"path": str(path), "sha256": pin},
    )


@pytest.fixture
def shared_linux_case(tmp_path, monkeypatch, request):
    """Use real original claims/ledger and a clearly simulated Linux kernel."""
    import hashlib
    import os
    import shutil
    import sys
    import tempfile
    from dataclasses import asdict
    from types import SimpleNamespace
    from uuid import uuid4

    from taskvalet.pool_models import MixedPoolProfile
    from taskvalet.swarm_host.inventory import Inventory, digest
    from taskvalet.swarm_host.mixed_ssh_profile import MixedSSHProfile
    from taskvalet.swarm_host.native_policy import native_pair_policy

    from . import linux_native
    from .coordination import CoordinationTrial
    from .coordination_native import make_budget

    case_root = Path(tempfile.mkdtemp(prefix="sl-", dir="/private/tmp"))
    request.addfinalizer(lambda: shutil.rmtree(case_root))
    options = {}
    if getattr(request, "param", None) in {"tls", "routed"}:
        from .routed_tls_fixture import RoutedTLSFixture
        from .tls_fixture import TLSFixture

        options["fixture_factory"] = (
            RoutedTLSFixture if request.param == "routed" else TLSFixture
        )
    with CoordinationTrial(case_root / "private" / "trial", **options) as trial:
        roots = []
        for role, (runtime, _) in trial.roles.items():
            record = {"member": role}
            for side in ("frontend", "runtime"):
                root = {
                    "root": str(case_root / "roots" / (role + "-" + side)),
                    "platform": "linux/amd64",
                    "sha256": "a" * 64,
                    "python": "/usr/bin/python3.12",
                    "taskvalet_package": "/opt/site/taskvalet",
                    "hugin_package": "/opt/site/gimle/hugin",
                    "coding_binary": None,
                }
                if runtime == "coding" and side == "runtime":
                    root["coding_binary"] = "/usr/bin/codex"
                record[side] = root
            roots.append(record)
        prepared = case_root / "prepared.json"
        prepared.write_text(json.dumps({"bindings": roots}))
        prepared.chmod(0o600)
        budget = make_budget(
            trial,
            prepare_only=True,
            prepared_roots=prepared,
            budget_micro_usd=2_000_000,
        )
        private, relay = trial.root.parent, case_root / "relay"
        records = []
        for binding in roots:
            role = binding["member"]
            member_private = private / role.replace("_", "-")
            paths = {
                "member": role,
                "private": str(private),
                "frontend_credential": str(member_private / "frontend.json"),
                "runtime_credential": str(member_private / "runtime.json"),
                "relay": str(relay),
                "frontend_root": binding["frontend"]["root"],
                "runtime_root": binding["runtime"]["root"],
                "frontend_uid": 0,
                "frontend_python": "/usr/bin/python3.12",
            }
            policy = native_pair_policy(
                budget.spec,
                role,
                private=private,
                frontend_credential=Path(paths["frontend_credential"]),
                runtime_credential=Path(paths["runtime_credential"]),
                relay=relay,
                frontend_root=Path(paths["frontend_root"]),
                runtime_root=Path(paths["runtime_root"]),
                frontend_uid=0,
            )
            records.append(
                {
                    "member": role,
                    "paths": paths,
                    "policy": json.loads(json.dumps(asdict(policy))),
                    "policy_sha256": policy.digest,
                }
            )
        services = case_root / "services"
        services.mkdir(mode=0o700)
        (services / "service-pairs.json").write_text(json.dumps(records))
        (services / "service-pairs.json").chmod(0o600)
        snapshot = budget.ledger.snapshot()
        origin = MixedSSHProfile.model_validate_json(
            json.dumps(
                {
                    "format": "taskvalet.mixed-ssh-profile/v1",
                    "execution": {
                        "ssh": {
                            "host_id": "1" * 64,
                            "runner_id": str(uuid4()),
                            "config_sha256": "2" * 64,
                        },
                        "session": {"session_id": str(uuid4())},
                        "execution_id": str(uuid4()),
                        "boot": snapshot["boot"],
                    },
                    "host_state_root": str(budget.host.root),
                    "service_preparation_root": str(services),
                    "bundle_root": str(case_root / "bundle"),
                    "preparation_sha256": "b" * 64,
                    "candidate_sha256": "c" * 64,
                    "spec": budget.spec.model_dump(mode="json"),
                    "lifetime": {
                        k: v
                        for k, v in snapshot.items()
                        if k == "boot" or k.endswith("_deadline")
                    },
                    "member_policies": {
                        r["member"]: r["policy_sha256"] for r in records
                    },
                }
            )
        )
        catalog = MixedPoolProfile(
            kind="mixed-swarm/v1",
            mode="offline-rehearsal/v1",
            name="fixture",
            project="fixture_native",
            mapping_sha256="d" * 64,
            preparation_sha256=origin.preparation_sha256,
            candidate_sha256=origin.candidate_sha256,
            run_spec_sha256=budget.spec.digest,
            member_policies=origin.member_policies,
            max_seconds=300,
        )
        directory = case_root / "driver"
        directory.mkdir(mode=0o700)
        context = {
            "format": "taskvalet.mixed-driver-context/v1",
            "execution_id": str(origin.execution.execution_id),
            "project": "fixture_native",
            "origin": origin.model_dump(mode="json"),
            "dispatch": {
                "execution_id": str(origin.execution.execution_id),
                "runner_id": str(origin.execution.ssh.runner_id),
                "session_id": str(origin.execution.session.session_id),
                "request_id": str(uuid4()),
                "profile_sha256": catalog.public()["sha256"],
                "project": "fixture_native",
                "revision": 1,
                "deadline": origin.lifetime.work_wall_deadline,
            },
            "services": str(services),
            "bundle": origin.bundle_root,
            "directory": str(directory),
            "work_wall_deadline": origin.lifetime.work_wall_deadline,
            "work_monotonic_deadline": origin.lifetime.work_monotonic_deadline,
            "units": catalog.unit_slots(),
            "catalog": catalog.public(),
        }
        context["sha256"] = digest(context)
        if getattr(request, "param", None) in {"tls", "routed"}:
            from .shared_linux_attachment import (
                export_attachment,
                restore_attachment,
            )

            attachment = directory / "attachment.json"
            pin = export_attachment(trial, budget, prepared, attachment)
            budget.host.submit(budget.spec.run_id, rehearsal=True)
            trial, _, _ = restore_attachment(
                context, attachment, pin, clock=budget.clock
            )
            request.addfinalizer(trial.stack.close)
        checks = {
            k: True
            for k in (
                "ipv6_blocked",
                "direct_ip_blocked",
                "private_hidden",
                "relay_hidden",
                "relay_connect_blocked",
                "credential_loaded",
                "tool_bridge_ready",
                "distinct_network_namespace",
                "loopback_only",
                "host_listener_blocked",
            )
        }
        starts = []

        class Kernel:
            """Simulate kernel operations only; guarded task API calls remain real."""

            def __init__(self, ledger, **kwargs):
                self.ledger = ledger

            def start(self, label, args, properties, *, seconds):
                unit = (
                    "tv-swarm-"
                    + budget.spec.digest[:20]
                    + "-"
                    + label
                    + ".service"
                )
                Inventory(self.ledger).unit(
                    unit, {"arguments": args, "properties": properties}
                )
                starts.append((label, args, properties, seconds))
                if label in {"guardian", "relay"}:
                    (private / (label + ".ready")).write_text(
                        json.dumps(
                            {"ready": True}
                            if label == "guardian"
                            else {
                                "incarnation": owner[0].relay_incarnation,
                                "run": budget.spec.run_id
                                + ":"
                                + budget.spec.package_sha256,
                            }
                        )
                    )
                else:
                    output = Path(
                        next(
                            p[len("StandardOutput=file:") :]
                            for p in properties
                            if p.startswith("StandardOutput=file:")
                        )
                    )
                    if label.startswith("front-"):
                        output.write_text(json.dumps({"port": 43191}))
                    else:
                        role = next(
                            r
                            for r in trial.roles
                            if hashlib.sha256(r.encode()).hexdigest()[:16]
                            == label.removeprefix("native-")
                        )
                        wire = json.dumps(checks) + "\n"
                        if "runpy.run_module" in args[-1]:
                            while (action := trial.next_step(role)) is not None:
                                trial.members[role].invoke_with_id(
                                    str(uuid4()), action[0], action[1]
                                )
                            wire += json.dumps({"review_observed": True}) + "\n"
                        output.write_text(wire)
                return unit, True

            def properties(self, unit, **kwargs):
                return {
                    "LoadState": "loaded",
                    "ActiveState": (
                        "active"
                        if unit.endswith(
                            ("-guardian.service", "-relay.service")
                        )
                        else "inactive"
                    ),
                    "MainPID": (
                        str(os.getpid())
                        if unit.endswith(
                            ("-guardian.service", "-relay.service")
                        )
                        else "0"
                    ),
                    "ControlPID": "0",
                }

        owner = []
        monkeypatch.setattr(linux_native, "LinuxHost", Kernel)
        monkeypatch.setattr(linux_native, "inspect_root", lambda root: None)
        monkeypatch.setattr(linux_native, "unix_reachable", lambda path: True)
        monkeypatch.setattr(
            linux_native, "process_identity", lambda pid: "fixture-process"
        )
        monkeypatch.setattr(linux_native, "host_clock", budget.clock)
        monkeypatch.setattr(
            linux_native,
            "sys",
            SimpleNamespace(platform="linux", executable=sys.executable),
        )
        monkeypatch.setattr(
            linux_native,
            "os",
            SimpleNamespace(
                geteuid=lambda: 0,
                getpid=os.getpid,
                readlink=lambda path: "fixture-host-net",
            ),
        )
        from taskvalet import lean_pool

        monkeypatch.setattr(lean_pool, "host_identity", lambda: "1" * 64)
        yield SimpleNamespace(
            trial=trial,
            budget=budget,
            context=context,
            prepared=prepared,
            starts=starts,
            checks=checks,
            owner=owner,
            services=services,
            catalog=catalog,
        )


@pytest.fixture
def tls_guardian_job(shared_guardian_case, managed_trial):
    """Record an exact synthetic job; retain another actor's uninventoried job."""
    import hashlib
    from dataclasses import asdict

    from taskvalet.swarm_host.inventory import Inventory

    trial = managed_trial.trial
    jobs = {}
    for role in ("a_hugin", "b_coding"):
        jobs[role] = trial.participants[role].call(
            "compute_submit",
            {"task": trial.tasks[role], "source": trial.sources[role]},
        )
    role = "a_hugin"
    Inventory(shared_guardian_case.ledger).job(
        jobs[role]["id"],
        role,
        {
            "binding": asdict(trial.bindings[role]),
            "compute_binding": trial.fixture.binding.model_dump(mode="json"),
            "source_sha256": hashlib.sha256(
                trial.sources[role].encode()
            ).hexdigest(),
        },
    )
    return jobs


@pytest.fixture
def shared_guardian_case(
    managed_trial, shared_driver_context, monkeypatch, request
):
    """Use actual ledger/receipts with explicitly simulated signalling and worker exit."""
    import time
    from dataclasses import asdict
    from types import SimpleNamespace
    from uuid import uuid4

    from taskvalet.mixed_systemd import MixedSystemdHost
    from taskvalet.swarm_host import fixture_services, linux
    from taskvalet.swarm_host.inventory import Inventory
    from taskvalet.swarm_host.notebook_profile import save_private

    from . import shared_linux

    c = managed_trial
    archive = (
        request.getfixturevalue("shared_archive_case")
        if getattr(request, "param", None)
        in {"tls", "routed", "routed-running"}
        else None
    )
    c.budget.host.submit(c.budget.spec.run_id, rehearsal=True)
    ledger = c.budget.ledger
    inventory = Inventory(ledger)
    for label in ("controller", "relay", "guardian"):
        inventory.unit(inventory.prefix + label + ".service", {})
    policy = next(m for m in c.budget.spec.members if m.max_jobs)
    job = str(uuid4())
    real_cleanup = getattr(request, "param", None) == "real-zero-job"
    if archive is not None:
        real_cleanup = False
    if not real_cleanup and archive is None:
        inventory.job(
            job,
            policy.name,
            {
                "binding": asdict(policy.binding),
                "compute_binding": policy.compute_binding.model_dump(
                    mode="json"
                ),
                "source_sha256": "a" * 64,
            },
        )
    directory = Path(shared_driver_context["directory"])
    config = {
        "shared_context": shared_driver_context,
        "spec": c.budget.spec.model_dump(mode="json"),
        "initial_snapshot": ledger.snapshot(),
        "ledger": str(ledger._directory),
        "compute_db": str(c.trial.root / "compute.sqlite3"),
        "boot": c.budget.clock().boot,
        "controller_pid": 123,
        "controller_start": "original",
        "ready": str(directory / "guardian.ready"),
        "receipt": str(directory / "cleanup.json"),
    }
    if archive is not None:
        config["job_transport"] = "fixture-tls/v1"
        config["network_attachment"] = archive.reference
    save_private(
        directory / "linux-summary.json",
        {
            "selected_only": True,
            "owner_queue_unchanged": True,
            "cross_team_reuse": True,
            "native_members": 5,
            "model_spend_micro_usd": 0,
            "formal_verification": False,
            "remote_qualified": False,
        },
    )
    if getattr(request, "param", None) != "routed-running":
        ledger.cancel()
    events = []
    monkeypatch.setattr(linux, "host_clock", c.budget.clock)
    monkeypatch.setattr(linux, "process_identity", lambda pid: "original")
    monkeypatch.setattr(
        linux.LinuxHost,
        "stop",
        lambda self, unit, **kwargs: events.append(("stop", unit)),
    )

    def cancel(spec, path, item, timeout):
        assert ("stop", inventory.prefix + "controller.service") in events
        events.append(("cancel", item["id"]))

    monkeypatch.setattr(fixture_services, "cancel_until", cancel)

    def stop(self, bound, *, stop_guardian=True):
        assert not stop_guardian
        assert (ledger._directory / "dispatch-fenced").exists()
        receipt = self._result()
        complete = receipt.cleanup.complete
        events.append(("shared-stop", complete))
        return {"jobs_stopped": complete, "accounting_reconciled": complete}

    if real_cleanup:
        monkeypatch.setattr(MixedSystemdHost, "_same_host", lambda self: None)
        monkeypatch.setattr(
            linux.LinuxHost,
            "properties",
            lambda *a, **k: {"LoadState": "loaded"},
        )

        def units(self, *args):
            guardian = inventory.prefix + "guardian.service"
            active = ("stop", guardian) not in events
            return [
                {
                    "slot_id": slot,
                    "unit": unit,
                    "active": active and unit == guardian,
                    "cgroup_empty": not (active and unit == guardian),
                }
                for slot, unit in self.execution.catalog.unit_slots().items()
            ]

        monkeypatch.setattr(MixedSystemdHost, "_units", units)
    else:
        monkeypatch.setattr(MixedSystemdHost, "stop", stop)
    progress = [0.0]
    base_mono, base_wall = time.monotonic(), time.time()

    def advance(seconds):
        progress[0] += 1000

    monkeypatch.setattr(
        shared_linux,
        "time",
        SimpleNamespace(
            monotonic=lambda: base_mono + progress[0],
            time=lambda: base_wall + progress[0],
            sleep=advance,
        ),
    )
    return SimpleNamespace(
        config=config,
        directory=directory,
        events=events,
        job=job,
        compute_db=Path(config["compute_db"]),
        ledger=ledger,
    )
