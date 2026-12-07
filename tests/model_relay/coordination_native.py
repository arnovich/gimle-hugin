"""Deterministic native model loops over actual Taskvalet member tool bridges.

This is a trusted-host test harness, not a production dispatcher or guardian.
Hugin runs its real Session in the test host; the pinned coding CLI uses a scoped
MCP-to-host bridge. Only the fixture host holds Taskvalet credentials/journals.
"""

from __future__ import annotations

import ast
import copy
import hashlib
import hmac
import json
import threading
import time
from collections.abc import Callable
from contextlib import contextmanager, nullcontext
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler
from importlib.resources import files
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch
from uuid import uuid4

from taskvalet.swarm_bridges import CodingAgentBridge, bind_hugin_member
from taskvalet.swarm_host.costs import SYNTHETIC_COST_BOUND_SHA256
from taskvalet.swarm_host.manager import HostRuns
from taskvalet.swarm_run import ClockReading, RunSpec

from .coordination import CoordinationTrial, RecordedTools
from .fake_provider import FakeProvider
from .metered_gateway import MeteredGateway, decode_json, fixture_package_digest
from .unix_relay import UnixRelay, _HTTPServer, member_frontend


def codex_schema(value: Any) -> Any:
    """Describe the CLI's observed schema projection; host validation stays exact.

    The native CLI omits documentation/defaults and scalar/collection bounds from
    model-facing MCP schemas. Types, required fields, enums and closed-object
    structure must survive. MemberTools retains the original full schemas.
    """
    if isinstance(value, list):
        return [codex_schema(item) for item in value]
    if not isinstance(value, dict):
        return value
    omitted = {
        "title",
        "default",
        "minimum",
        "maximum",
        "minLength",
        "maxLength",
        "maxItems",
        "pattern",
        "format",
    }
    projected = {
        key: (
            {name: codex_schema(schema) for name, schema in item.items()}
            if key in {"properties", "$defs"}
            else codex_schema(item)
        )
        for key, item in value.items()
        if key not in omitted
    }
    if projected.get("type") == "object":
        projected.setdefault("properties", {})
    return projected


class CoordinationProvider(FakeProvider):
    """Issue prescribed actions only after observing actual prior tool feedback."""

    def __init__(self, trial: CoordinationTrial, role: str) -> None:
        """Use a fixed fake model and bounded per-member conversation."""
        self.trial, self.role, self.current = trial, role, None
        super().__init__(model="synthetic-only", max_turns=12)

    def validate(self, body: dict, turn: int) -> dict:
        """Require the real previous result and the exact installed tool schema."""
        member = self.trial.members[self.role]
        if len(member.calls) != turn - 1:
            raise ValueError("unexpected_native_tool_count")
        if turn > 1:
            previous = member.calls[-1]["result"]
            identity = f"call_coord_{turn - 1}"
            if "messages" in body:
                feedback = [
                    m
                    for m in body["messages"]
                    if m.get("role") == "tool"
                    and m.get("tool_call_id") == identity
                ]
                if len(feedback) != 1:
                    raise ValueError("missing_native_feedback")
                texts = {
                    p.get("text")
                    for p in feedback[0]["content"]
                    if p.get("type") == "text"
                }
                # Private IPC canonicalizes JSON object order. Hugin renders
                # nested values as Python text; compare those literal values,
                # preserving every field instead of depending on dict order.
                for key, value in {
                    **previous["content"],
                    "is_error": previous["is_error"],
                }.items():
                    if f"{key}: {value}" in texts:
                        continue
                    candidates = [
                        text[len(key) + 2 :]
                        for text in texts
                        if text.startswith(key + ": ")
                    ]
                    if (
                        not isinstance(value, (dict, list))
                        or len(candidates) != 1
                    ):
                        raise ValueError("native_feedback_changed")
                    try:
                        actual = ast.literal_eval(candidates[0])
                    except (ValueError, SyntaxError):
                        raise ValueError("native_feedback_changed") from None
                    if json.dumps(actual, sort_keys=True) != json.dumps(
                        value, sort_keys=True
                    ):
                        raise ValueError("native_feedback_changed")
            else:
                feedback = [
                    m
                    for m in body["input"]
                    if m.get("type") == "function_call_output"
                    and m.get("call_id") == identity
                ]
                if len(feedback) != 1:
                    raise ValueError("missing_native_feedback")
                decoded = []
                for part in feedback[0]["output"]:
                    if part.get("type") == "input_text":
                        try:
                            decoded.append(json.loads(part["text"]))
                        except json.JSONDecodeError:
                            pass
                if decoded != [previous["content"]]:
                    raise ValueError("native_feedback_changed")
        self.current = self.trial.next_step(self.role)
        if self.current is None:
            return {"name": "unused", "namespace": None}
        name, _ = self.current
        expected = next(
            d["input_schema"] for d in member.definitions() if d["name"] == name
        )
        if "input" in body:
            expected = codex_schema(expected)
        found = []

        def visit(tools: list[dict], namespace: str | None = None) -> None:
            for tool in tools:
                if tool.get("type") == "namespace":
                    visit(tool["tools"], tool["name"])
                else:
                    item = tool.get("function", tool)
                    if item.get("name") == name:
                        if item.get("parameters") != expected:
                            raise ValueError("native_schema_changed")
                        found.append(
                            {"name": item["name"], "namespace": namespace}
                        )

        visit(body["tools"])
        if len(found) != 1:
            raise ValueError("missing_scoped_tool")
        return found[0]

    def arguments(self, turn: int) -> str:
        """Return arguments referencing actual committed receipt IDs."""
        return json.dumps(self.current[1])

    def chat(self, turn: int, tool: dict) -> dict:
        """Reuse the qualified native frame shape with unique conversation IDs."""
        frame = super().chat(3 if self.current is None else 1, tool)
        return json.loads(
            json.dumps(frame).replace("call_fixture_1", f"call_coord_{turn}")
        )

    def responses(self, turn: int, tool: dict) -> list[dict]:
        """Preserve native Responses SSE rather than flattening tool messages."""
        frames = super().responses(3 if self.current is None else 1, tool)
        raw = json.dumps(frames).replace("call_fixture_1", f"call_coord_{turn}")
        raw = raw.replace("fc_fixture_1", f"fc_coord_{turn}")
        raw = raw.replace("resp_fixture_1", f"resp_coord_{turn}")
        return json.loads(raw)


def make_budget(
    trial: CoordinationTrial,
    *,
    prepare_only: bool = False,
    clock: Callable[[], ClockReading] | None = None,
    run_id: str = "task004-native-coordination",
    budget_micro_usd: int = 300,
    work_seconds: int = 300,
    cleanup_seconds: int = 360,
    prepared_roots: Path | None = None,
) -> SimpleNamespace:
    """Bind five actual fixture claims to one canonical synthetic-only ledger."""

    def fixture_clock() -> ClockReading:
        return ClockReading(
            "task004-fixture-boot", time.monotonic(), time.time()
        )

    clock = fixture_clock if clock is None else clock
    members = []
    for role, (runtime, preset) in trial.roles.items():
        members.append(
            {
                "name": role,
                "runtime": runtime,
                "preset": preset,
                "preset_sha256": hashlib.sha256(
                    files("taskvalet")
                    .joinpath("presets", preset + ".json")
                    .read_bytes()
                ).hexdigest(),
                "journal_ref": "fixture-" + role,
                "binding": asdict(trial.bindings[role]),
                "model": "synthetic-only",
                "cost_bound_sha256": SYNTHETIC_COST_BOUND_SHA256,
                "max_calls": 12,
                "max_tool_calls": 16,
                "max_call_micro_usd": 10,
                "max_request_bytes": 1000000,
                "max_output_tokens": 128,
                "max_jobs": 2 if preset == "researcher" else 0,
                "job_seconds": 60,
                "job_memory_mib": 4096,
                "compute_binding": trial.fixture.binding.model_dump(
                    mode="json"
                ),
            }
        )
    spec = RunSpec.model_validate_json(
        json.dumps(
            {
                "format": "taskvalet.swarm-run/v1",
                "run_id": run_id,
                "package_sha256": fixture_package_digest(
                    prepared_roots=prepared_roots
                ),
                "budget_micro_usd": budget_micro_usd,
                "work_seconds": work_seconds,
                "cleanup_seconds": cleanup_seconds,
                "members": members,
            }
        )
    )
    host = HostRuns(trial.root / "canonical-host", clock=clock)
    ledger = host.prepare(spec)
    if not prepare_only:
        host.submit(spec.run_id, rehearsal=True)
    trial.stack.callback(ledger.cancel)
    return SimpleNamespace(
        host=host,
        ledger=ledger,
        spec=spec,
        clock=clock,
        prepared_roots=prepared_roots,
        tokens={role: uuid4().hex + uuid4().hex for role in trial.roles},
    )


class ToolService:
    """Bounded scoped coding-host service; raw Taskvalet state never crosses it."""

    def __init__(
        self, provider: RecordedTools, *, definitions: list[dict] | None = None
    ) -> None:
        """Keep the real CodingAgentBridge in the trusted fixture host."""
        self.bridge = CodingAgentBridge(provider)
        self.token = uuid4().hex + uuid4().hex
        self.definitions = copy.deepcopy(
            provider.definitions() if definitions is None else definitions
        )

    def __enter__(self) -> ToolService:
        """Start one localhost fixture listener with no forwarding facility."""
        self.bridge.__enter__()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def setup(self) -> None:
                """Bound the entire owned connection, including incomplete headers."""
                super().setup()
                self.timer = threading.Timer(10, self.expire)
                self.timer.daemon = True
                self.timer.start()

            def expire(self) -> None:
                """Interrupt blocked fixture I/O during shutdown or timeout."""
                import socket

                try:
                    self.connection.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass

            def finish(self) -> None:
                """Reap the timer before the listener joins its handlers."""
                self.timer.cancel()
                self.timer.join()
                super().finish()

            def log_message(self, *args: Any) -> None:
                """Do not log capabilities or tool payloads."""

            def do_POST(self) -> None:
                """Accept only the member's named tools with a separate capability."""
                self.close_connection = True
                self.connection.settimeout(5)
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                    if (
                        self.path != "/invoke"
                        or not 0 < size <= 1000000
                        or len(self.headers.get_all("Authorization", [])) != 1
                        or len(self.headers.get_all("Content-Length", [])) != 1
                        or self.headers.get("Transfer-Encoding")
                        or self.headers.get("Content-Encoding")
                        or not hmac.compare_digest(
                            self.headers.get("Authorization", ""),
                            "Bearer " + owner.token,
                        )
                    ):
                        raise ValueError("fixture_tool_auth")
                    body = decode_json(self.rfile.read(size).decode())
                    if (
                        set(body) != {"name", "arguments"}
                        or type(body["name"]) is not str
                        or type(body["arguments"]) is not dict
                    ):
                        raise ValueError("fixture_tool_envelope")
                    result = owner.bridge.invoke_result(
                        body["name"], body["arguments"]
                    )
                    raw = json.dumps(result).encode()
                    if len(raw) > 1000000:
                        raise ValueError("fixture_tool_output_bound")
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(raw)))
                    self.end_headers()
                    self.wfile.write(raw)
                except Exception:
                    self.send_error(403, "fixture tool refused")

        self.server = _HTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever)
        self.thread.start()
        return self

    def __exit__(self, *args: Any) -> None:
        """Quiesce the service before closing the original guarded bridge."""
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.bridge.__exit__(*args)

    def descriptor(self) -> dict:
        """Return only a local tool capability and sanitized public descriptors."""
        return {
            "url": f"http://127.0.0.1:{self.server.server_port}/invoke",
            "token": self.token,
            "definitions": self.definitions,
        }


def write_mcp_helper(directory: Path, service: dict) -> tuple[Path, Path]:
    """Make a stdlib-only fixed MCP client, holding no Taskvalet credential."""
    descriptor = directory / "tool-service.json"
    descriptor.write_text(json.dumps(service))
    descriptor.chmod(0o600)
    helper, journal = (
        directory / "fixture_mcp.py",
        directory / "mcp-journal.jsonl",
    )
    helper.write_text(
        """import json,os,re,sys,urllib.request,uuid
from pathlib import Path
from urllib.parse import urlparse
service=json.loads(Path(sys.argv[2]).read_text())
parsed=urlparse(service['url'])
if parsed.scheme!='http' or parsed.hostname!='127.0.0.1' or not parsed.port or parsed.username or parsed.password or parsed.query or parsed.fragment or (parsed.path!='/invoke' and not re.fullmatch(r'/members/[a-z][a-z0-9_-]{0,63}/tools/invoke',parsed.path)):
    raise RuntimeError('fixture_origin')
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None
allowed={d['name']:d for d in service['definitions']}
pending=Path(sys.argv[1]+'.pending.json')
if pending.exists():raise RuntimeError('fixture_tool_reconciliation_required')
count=0
for line in sys.stdin:
    request=json.loads(line)
    if 'id' not in request:continue
    method=request.get('method')
    if method=='initialize':
        result={'protocolVersion':request['params']['protocolVersion'],'capabilities':{'tools':{}},'serverInfo':{'name':'scoped-taskvalet-fixture','version':'1'}}
    elif method=='tools/list':
        result={'tools':[{'name':d['name'],'description':d['description'],'inputSchema':d['input_schema'],'annotations':{'readOnlyHint':False,'destructiveHint':False,'openWorldHint':False}} for d in allowed.values()]}
    elif method=='tools/call':
        count+=1
        name=request['params']['name']
        if count>16 or name not in allowed:raise RuntimeError('fixture_tool_bound')
        args=request['params']['arguments']
        data=json.dumps({'name':name,'arguments':args}).encode()
        identity=str(uuid.uuid4())
        with os.fdopen(os.open(pending,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'w') as intent:
            json.dump({'request_id':identity,'mcp_id':request['id'],'name':name,'arguments':args},intent)
            intent.flush();os.fsync(intent.fileno())
        req=urllib.request.Request(service['url'],data=data,headers={'Authorization':'Bearer '+service['token'],'Content-Type':'application/json','Idempotency-Key':identity})
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
        with opener.open(req,timeout=5) as response:
            raw=response.read(1000001)
        if len(raw)>1000000:raise RuntimeError('fixture_output_bound')
        value=json.loads(raw)
        with open(sys.argv[1],'a') as log:
            log.write(json.dumps({'request_id':identity,'name':name,'arguments':args,'is_error':value['is_error']})+'\\n')
            log.flush();os.fsync(log.fileno())
        result={'content':[{'type':'text','text':json.dumps(value['content'])}],'isError':value['is_error']}
    elif method=='ping':result={}
    else:raise RuntimeError('fixture_method')
    print(json.dumps({'jsonrpc':'2.0','id':request['id'],'result':result}),flush=True)
    if method=='tools/call':pending.unlink()
"""
    )
    return helper, journal


def run_hugin(
    trial: CoordinationTrial,
    role: str,
    endpoint: SimpleNamespace,
    token: str,
    workspace: Path,
    *,
    tools: Any = None,
) -> dict:
    """Execute real Session/SDK/tool interactions with an explicit fake transport."""
    import openai
    from taskvalet.swarm_presets import load_swarm_preset

    from gimle.hugin.agent.config import Config
    from gimle.hugin.agent.environment import Environment
    from gimle.hugin.agent.session import Session
    from gimle.hugin.agent.task import Task
    from gimle.hugin.llm.models.openai import OpenAIModel
    from gimle.hugin.storage.local import LocalStorage

    workspace.mkdir(mode=0o700)
    profile = load_swarm_preset(trial.roles[role][1])
    with openai.OpenAI(
        base_url=endpoint.base_url,
        api_key=token,
        max_retries=0,
        http_client=openai.DefaultHttpxClient(trust_env=False),
    ) as client:
        model = OpenAIModel(
            "synthetic-only", client=client, tool_choice="auto", max_tokens=128
        )

        def completion(**kwargs: Any) -> dict:
            if kwargs.pop("llm_model") != "synthetic-only":
                raise ValueError("Fixture model changed")
            return model.chat_completion(**kwargs).to_dict()

        with (
            patch(
                "gimle.hugin.llm.completion.get_model_registry",
                side_effect=RuntimeError("ambient model refused"),
            ),
            patch(
                "gimle.hugin.llm.completion.ensure_credentials_loaded",
                side_effect=RuntimeError("ambient credential refused"),
            ),
        ):
            with Session(
                Environment(storage=LocalStorage(str(workspace / "storage"))),
                completion=completion,
            ) as session:
                agent = session.create_agent_from_task(
                    Config(
                        name=role,
                        description="Offline native coordination",
                        system_template=profile.instructions,
                        llm_model="synthetic-only",
                        tools=[],
                        enable_builtin_agents=False,
                    ),
                    Task(
                        name="fixture",
                        description="Fixture",
                        prompt="Follow scoped Taskvalet tools.",
                    ),
                )
                with bind_hugin_member(
                    agent, tools if tools is not None else trial.members[role]
                ) as aliases:
                    agent.config.tools = aliases
                    # The final model-issued tool requests Review. Stop before
                    # another provider request, while allowing its ToolCall to run.
                    calls = 4 if role != "reviewer" else 8
                    session.run(max_llm_calls=calls, max_iterations=100)
                if (
                    trial.next_step(role) is not None
                    or not session.limit_reached
                ):
                    raise RuntimeError("Native Hugin did not stop at Review")
                return {
                    "runtime": "hugin",
                    "calls": session.llm_calls,
                    "stopped_at_review": True,
                }


def review_stop_output(
    stdout: str, exit_code: int, base_url: str, task: str
) -> bool:
    """Accept only the exact terminal refusal after a completed result tool."""
    try:
        if type(exit_code) is not int or exit_code != 1:
            return False
        events = [
            json.loads(line) for line in stdout.splitlines() if line.strip()
        ]
        if not events or any(type(event) is not dict for event in events):
            return False
        expected = (
            "unexpected status 503 Service Unavailable: private relay refused, url: "
            + base_url
            + "/responses"
        )
        errors = [event for event in events if event.get("type") == "error"]
        failures = [
            event for event in events if event.get("type") == "turn.failed"
        ]
        tools = [
            event["item"]
            for event in events
            if event.get("type") == "item.completed"
            and event.get("item", {}).get("type") == "mcp_tool_call"
        ]
        return (
            len(errors) == len(failures) == 1
            and events[-1] == failures[0]
            and events[-2] == errors[0]
            and errors[0].get("message") == expected
            and failures[0].get("error", {}).get("message") == expected
            and not any(
                event.get("type") == "turn.completed" for event in events
            )
            and bool(tools)
            and all(
                tool.get("status") == "completed" and tool.get("error") is None
                for tool in tools
            )
            and tools[-1].get("tool") == "taskvalet_result"
            and tools[-1].get("arguments", {}).get("task") == task
        )
    except (ValueError, KeyError, TypeError, AttributeError):
        return False


def run_native_trial(
    trial: CoordinationTrial,
    workspace: Path,
    *,
    management: Any = None,
    shared_context: dict | None = None,
) -> dict:
    """Compose existing ledger, Unix transport, native loops and guarded authority."""
    from taskvalet.swarm_member import AssignmentBinding

    from .codex_fixture import run_codex

    workspace.mkdir(mode=0o700)
    if management is None:
        budget = make_budget(trial)
    else:
        if management.trial is not trial:
            raise ValueError("Managed lifetime belongs to another trial")
        if shared_context is None:
            management.admit()
        else:
            management.attach_shared(shared_context)
        budget = management.budget
    runs, observations = {}, []
    refused = []

    def claim_check(role: str) -> bool:
        try:
            current = trial.participants[role].call(
                "assignment", {"task": trial.tasks[role]}
            )
            valid = AssignmentBinding.from_task(current) == trial.bindings[role]
        except ValueError:
            valid = False
        if not valid:
            refused.append(role)
        return valid

    def own(label: str, factory: Any) -> Any:
        """Use recorded managed ownership only when explicitly selected."""
        return (
            management.own(label, factory)
            if management is not None
            else factory()
        )

    @contextmanager
    def local_frontend(relay, role, dialect):
        """Give managed native members only model/tool HTTP capabilities."""
        if management is None:
            with own(
                role + "-frontend",
                lambda: member_frontend(relay, role, dialect=dialect),
            ) as frontend:
                yield frontend, None
            return
        from taskvalet.swarm_host.ipc import Endpoint
        from taskvalet.swarm_host.native_tools import BrokerChannel, HTTPTools

        path = relay.path.with_name("tools.sock")
        with own(
            role + "-tool-broker",
            lambda: Endpoint(path, management.tool_message),
        ):
            channel = BrokerChannel(path, role, budget.tokens[role])
            with own(
                role + "-frontend",
                lambda: member_frontend(
                    relay, role, dialect=dialect, tools=channel
                ),
            ) as frontend:
                yield frontend, HTTPTools(
                    frontend.tools_url, frontend.tool_token
                )

    for role, (runtime, _) in trial.roles.items():
        with own(
            role + "-provider", lambda: CoordinationProvider(trial, role)
        ) as upstream:
            core = MeteredGateway(budget, upstream, claim_check=claim_check)
            with own(role + "-relay", lambda: UnixRelay(core)) as relay:
                dialect = "hugin" if runtime == "hugin" else "codex"
                with local_frontend(relay, role, dialect) as (
                    frontend,
                    http_tools,
                ):
                    directory = workspace / role
                    if runtime == "hugin":
                        result = run_hugin(
                            trial,
                            role,
                            frontend.endpoint(),
                            frontend.token,
                            directory,
                            tools=http_tools,
                        )
                    else:
                        directory.mkdir(mode=0o700)
                        # Broker discovery acquires the native control lease.
                        # Resolve it before managed resource startup takes it.
                        if http_tools is not None:
                            service = {
                                "url": frontend.tools_url + "/invoke",
                                "token": frontend.tool_token,
                                "definitions": http_tools.definitions(),
                            }
                            tool_context = nullcontext(service)
                        else:
                            definitions = trial.members[role].definitions()
                            tool_context = own(
                                role + "-tools",
                                lambda: ToolService(
                                    trial.members[role], definitions=definitions
                                ),
                            )
                        with tool_context as tools:
                            launch = (
                                {"launcher": management.launch}
                                if management is not None
                                else {}
                            )
                            native = run_codex(
                                directory,
                                frontend.endpoint(),
                                model="synthetic-only",
                                token=frontend.token,
                                tool_service=(
                                    tools
                                    if isinstance(tools, dict)
                                    else tools.descriptor()
                                ),
                                denied_paths=(trial.root,),
                                denied_sockets=(
                                    (trial.fixture.route_socket,)
                                    if hasattr(trial.fixture, "route_socket")
                                    else ()
                                ),
                                **launch,
                            )
                        # The CLI may ask for a closing model turn after the
                        # result tool commits Review. Refuse it before reserving.
                        assert (
                            review_stop_output(
                                native["stdout"],
                                native["exit"],
                                frontend.endpoint().base_url,
                                trial.tasks[role],
                            )
                            and refused.count(role) == 1
                            and trial.next_step(role) is None
                        ), (
                            native["stderr"][-2000:],
                            native["stdout"][-4000:],
                            upstream.errors,
                        )
                        result = {
                            "runtime": "codex",
                            "exit": native["exit"],
                            "stopped_at_review": True,
                            "calls": len(upstream.requests),
                            "tool_calls": native["mcp_calls"],
                            "binary_sha256": native["binary_sha256"],
                            "control_socket_mask_checked": native.get(
                                "control_socket_mask_checked", False
                            ),
                        }
                    assert not upstream.errors, upstream.errors
                    relay.wait_for_acks(len(upstream.requests))
                    runs[role] = result
            observations.extend(core.observations)
    report = trial.report()
    # All native children and local channels have stopped. Seal accounting too;
    # this ledger operation claims no process or compute-job cleanup.
    managed_cleanup = management.cancel() if management is not None else None
    if management is None:
        budget.ledger.cancel()
    else:
        assert managed_cleanup["complete"], managed_cleanup
    snapshot = budget.host.open(budget.spec.run_id).snapshot()
    assert snapshot["calls"] == sum(r["calls"] for r in runs.values())
    assert snapshot["exposure_micro_usd"] == snapshot["calls"] * 5
    assert snapshot["unsettled_calls"] == 0
    assert snapshot["state"] == "cancelled"
    assert refused == ["b_coding", "a_coding"]
    report.update(
        {
            "native_runs": runs,
            "ledger": snapshot,
            "observations": observations,
            "package_sha256": budget.spec.package_sha256,
            "post_review_model_refusals": refused,
            "hugin_execution": "actual Session/SDK in trusted fixture host, not OS-isolated",
            "coding_execution": "pinned CLI child with exact local model/tool ports",
        }
    )
    if managed_cleanup is not None:
        report["managed_cleanup"] = managed_cleanup
    (trial.root / "native-result.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    return report
