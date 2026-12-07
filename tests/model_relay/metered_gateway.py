"""Offline native-protocol adapter over Taskvalet's real synthetic-only relay.

Native JSON/SSE is preserved, not rendered into a language prompt. The existing
relay's prompt/text fields carry a versioned opaque transport envelope. This is
test integration, not a live-price contract, new ledger or production gateway.
"""

import hashlib
import hmac
import inspect
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse
from uuid import uuid4

import httpx
from lark import Lark
from taskvalet.swarm_host.costs import (
    SYNTHETIC_CHARGE_MICRO_USD,
    validate_cost_bounds,
)
from taskvalet.swarm_host.manager import HostRuns
from taskvalet.swarm_host.relay import MeteredRelay
from taskvalet.swarm_run import RunLedger, RunRefused

FORMAT = "task004.synthetic-native-envelope/v1"
MAX_RESPONSE = 200_000
SSE = Lark(
    Path(__file__).with_name("native_sse.lark").read_text(), parser="lalr"
)
PATHS = {"hugin": "/chat/completions", "codex": "/responses"}
FIELDS = {
    "hugin": {
        "model",
        "messages",
        "tools",
        "tool_choice",
        "temperature",
        "parallel_tool_calls",
        "max_completion_tokens",
    },
    "codex": {
        "model",
        "input",
        "tools",
        "tool_choice",
        "parallel_tool_calls",
        "reasoning",
        "store",
        "include",
        "prompt_cache_key",
        "client_metadata",
        "stream",
        "max_output_tokens",
    },
}


def fixture_package_digest(*, prepared_roots: Path | None = None) -> str:
    """Bind this adapter and actual Taskvalet accounting sources, not placeholders."""
    directory = Path(__file__).resolve().parent
    sources = [
        directory / name
        for name in [
            "check_cli_configuration.py",
            "metered_gateway.py",
            "native_sse.lark",
            "fake_provider.py",
            "codex_fixture.py",
            "hugin_budget_runner.py",
            "shared_native_fixture.py",
            "unix_relay.py",
            "coordination.py",
            "coordination_native.py",
            "managed_coordination.py",
            "linux_native.py",
            "linux_native_relay.py",
            "worker_exit.py",
            "linux_recovery.py",
            "remote_qualification.py",
            "shared_linux.py",
            "shared_linux_attachment.py",
            "shared_tls_attachment.py",
            "private_api_route.py",
            "routed_tls_fixture.py",
            "shared_runner_flow.py",
            "tls_fixture.py",
            "tls_api.py",
            "tls_controlled.py",
        ]
    ]
    from gimle.hugin.agent.session import Session
    from gimle.hugin.integrations.unix_transport import UnixRelayClient
    from gimle.hugin.interaction.ask_oracle import AskOracle
    from gimle.hugin.llm.models.openai import OpenAIModel

    sources += [
        Path(inspect.getfile(value))
        for value in (Session, AskOracle, OpenAIModel, UnixRelayClient)
    ]
    sources += [
        Path(inspect.getfile(cls))
        for cls in [RunLedger, MeteredRelay, HostRuns, validate_cost_bounds]
    ]
    from taskvalet.swarm_bridges import CodingAgentBridge, bind_hugin_member
    from taskvalet.swarm_conformance import _Fixture
    from taskvalet.swarm_host.broker import MemberBroker
    from taskvalet.swarm_host.fixture_services import fixture_cancel
    from taskvalet.swarm_host.inventory import Inventory
    from taskvalet.swarm_host.linux import cleanup
    from taskvalet.swarm_host.native_bootstrap import NativeService
    from taskvalet.swarm_host.native_frontend import NativeFrontend
    from taskvalet.swarm_host.native_tools import HTTPTools
    from taskvalet.swarm_member import MemberTools

    sources += [
        Path(inspect.getfile(value))
        for value in (
            CodingAgentBridge,
            bind_hugin_member,
            _Fixture,
            MemberTools,
            MemberBroker,
            Inventory,
            NativeFrontend,
            NativeService,
            HTTPTools,
            cleanup,
            fixture_cancel,
        )
    ]
    pins = {
        str(path): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sources
    }
    from .check_cli_configuration import BINARY, PIN

    if prepared_roots is not None:
        pins["linux-prepared-roots-sha256"] = hashlib.sha256(
            prepared_roots.read_bytes()
        ).hexdigest()
    pins["expected-codex-binary-sha256"] = PIN
    pins["expected-codex-executable"] = str(BINARY)
    return hashlib.sha256(canonical(pins).encode()).hexdigest()


def canonical(value: dict) -> str:
    """Hash semantic JSON without nonfinite numbers or implicit default=str."""
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def unique(pairs: list) -> dict:
    """Reject ambiguous duplicate JSON fields."""
    result = {}
    for key, value in pairs:
        if key in result:
            raise RunRefused("Ambiguous native JSON")
        result[key] = value
    return result


def decode_json(raw: str) -> dict:
    """Decode bounded upstream/client JSON without reflecting payloads."""
    value = json.loads(raw, object_pairs_hook=unique)
    if type(value) is not dict:
        raise RunRefused("Native JSON must be an object")
    canonical(value)
    return value


def validated_usage(usage: dict, member: str, limit: int) -> dict:
    """Keep missing/malformed usage uncertain; fake fees are not token prices."""
    if type(usage) is not dict:
        raise RunRefused("Missing native usage")
    names = (
        ("prompt_tokens", "completion_tokens")
        if member == "hugin"
        else ("input_tokens", "output_tokens")
    )
    allowed = set(names) | {"total_tokens"}
    if member == "codex":
        allowed |= {"input_tokens_details", "output_tokens_details"}
    if set(usage) - allowed:
        raise RunRefused("Unknown usage categories")
    values = [usage.get(name) for name in (*names, "total_tokens")]
    if any(
        type(value) is not int or not 0 <= value <= 2**53 - 1
        for value in values
    ):
        raise RunRefused("Unconfirmed native usage")
    input_tokens, output_tokens, total = values
    if total != input_tokens + output_tokens or output_tokens > limit:
        raise RunRefused("Native usage exceeds policy")
    for field, category, maximum in [
        ("input_tokens_details", "cached_tokens", input_tokens),
        ("output_tokens_details", "reasoning_tokens", output_tokens),
    ]:
        details = usage.get(field, {})
        if type(details) is not dict or set(details) - {category}:
            raise RunRefused("Unknown usage details")
        count = details.get(category, 0)
        if type(count) is not int or not 0 <= count <= maximum:
            raise RunRefused("Invalid native usage details")
    return {
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total,
    }


def terminal_usage(raw: bytes, member: str, limit: int) -> dict:
    """Inspect only a complete native terminal result, never an early delta."""
    if len(raw) > MAX_RESPONSE:
        raise RunRefused("Native response bound")
    if member == "hugin":
        value = decode_json(raw.decode("utf-8"))
        choices = value.get("choices")
        if (
            value.get("model") != "synthetic-only"
            or value.get("object") != "chat.completion"
            or type(choices) is not list
            or len(choices) != 1
            or type(choices[0]) is not dict
            or choices[0].get("finish_reason")
            not in {"stop", "tool_calls", "length", "content_filter"}
        ):
            raise RunRefused("Unconfirmed native completion")
        return validated_usage(value.get("usage"), member, limit)
    try:
        tree = SSE.parse(raw.decode("utf-8"))
        events = []
        for index, node in enumerate(tree.children):
            event_name, data = node.children
            event = decode_json(str(data))
            if (
                event.get("type") != str(event_name)
                or type(event.get("sequence_number")) is not int
                or event["sequence_number"] != index
            ):
                raise RunRefused("Invalid native stream sequence")
            events.append(event)
        terminal = [
            e
            for e in events
            if e["type"]
            in {"response.completed", "response.incomplete", "response.failed"}
        ]
        if len(terminal) != 1 or events[-1] != terminal[0]:
            raise RunRefused("Missing or ambiguous native terminal")
        final = terminal[0]
        status = {
            "response.completed": "completed",
            "response.incomplete": "incomplete",
        }.get(final["type"])
        response = final.get("response", {})
        created = (
            events[0].get("response", {})
            if events[0]["type"] == "response.created"
            else {}
        )
        identity = created.get("id")
        if (
            type(identity) is not str
            or not identity
            or status is None
            or response.get("status") != status
            or response.get("model") != "synthetic-only"
            or response.get("id") != identity
            or any(
                "response" in event and event["response"].get("id") != identity
                for event in events
            )
        ):
            raise RunRefused("Unconfirmed native terminal")
        return validated_usage(response.get("usage"), member, limit)
    except RunRefused:
        raise
    except Exception:
        raise RunRefused("Unusable native stream") from None


def local_tools(tools: list, depth: int = 0) -> None:
    """Refuse server-side billable tools; preserve client function/custom schemas."""
    if type(tools) is not list or depth > 8:
        raise RunRefused("Unsupported native tools")
    for item in tools:
        if type(item) is not dict or item.get("type") not in {
            "function",
            "custom",
            "namespace",
        }:
            raise RunRefused("Server-side tools not admitted")
        if item["type"] == "namespace":
            local_tools(item.get("tools"), depth + 1)


class MeteredGateway:
    """One fake-only gateway, real MeteredRelay and one canonical shared ledger."""

    def __init__(
        self,
        budget,
        upstream,
        *,
        drop_after_settle: bool = False,
        claim_check=None,
    ) -> None:
        """Retain only fixture capabilities; never register actors or launch work."""
        self.budget, self.upstream = budget, upstream
        self.observations: list[dict] = []
        self.closed = threading.Event()
        self.drop_after_settle = drop_after_settle
        self.claim_check = claim_check
        self.server = None
        origin = urlparse(upstream.base_url)
        if (
            upstream.model != "synthetic-only"
            or origin.scheme != "http"
            or origin.hostname != "127.0.0.1"
            or origin.port != upstream.server.server_port
            or origin.path != "/v1"
            or origin.username
            or origin.password
            or origin.query
            or origin.fragment
        ):
            raise RunRefused("Only the local fixed-charge fake is supported")
        if (
            budget.ledger.specification() != budget.spec
            or budget.spec.package_sha256
            != fixture_package_digest(
                prepared_roots=getattr(budget, "prepared_roots", None)
            )
        ):
            raise RunRefused("Prepared native package or policy differs")
        self.policies = {m.name: m for m in budget.spec.members}
        self.dialects = {
            name: "hugin" if policy.runtime == "hugin" else "codex"
            for name, policy in self.policies.items()
        }
        self.paths = {
            name: PATHS[dialect] for name, dialect in self.dialects.items()
        }
        if set(self.policies) != set(budget.tokens):
            raise RunRefused(
                "Fixture capabilities differ from prepared members"
            )
        self.relay = MeteredRelay(
            budget.ledger, budget.tokens, self._provider, budget.clock
        )

    def exchange(
        self, member: str, token: str, request_id: str, body: dict
    ) -> dict:
        """Normalize only an absent output cap, then use real reserve/settle logic."""
        expected = self.budget.tokens.get(member)
        if (
            self.closed.is_set()
            or type(token) is not str
            or expected is None
            or not hmac.compare_digest(expected, token)
        ):
            raise RunRefused("Native relay authentication refused")
        if (
            type(request_id) is not str
            or re.fullmatch(r"[A-Za-z0-9._-]{1,128}", request_id) is None
        ):
            raise RunRefused("Invalid native attempt ID")
        policy = self.policies[member]
        if self.claim_check is not None and not self.claim_check(member):
            raise RunRefused("Fixture member no longer admitted")
        dialect = self.dialects[member]
        if (
            type(body) is not dict
            or set(body) - FIELDS[dialect]
            or body.get("model") != policy.model
        ):
            raise RunRefused("Native policy refused")
        local_tools(body.get("tools"))
        if dialect == "codex" and (
            body.get("store") is not False or body.get("stream") is not True
        ):
            raise RunRefused("Only stateless SSE is admitted")
        normalized = dict(body)
        limit_field = (
            "max_completion_tokens"
            if dialect == "hugin"
            else "max_output_tokens"
        )
        normalized.setdefault(limit_field, policy.max_output_tokens)
        limit = normalized[limit_field]
        if type(limit) is not int or not 1 <= limit <= policy.max_output_tokens:
            raise RunRefused("Native output bound refused")
        envelope = {
            "format": FORMAT,
            "member": member,
            "request_id": request_id,
            "original_sha256": hashlib.sha256(
                canonical(body).encode()
            ).hexdigest(),
            "body": normalized,
        }
        payload = {
            "model": policy.model,
            "max_output_tokens": limit,
            "prompt": canonical(envelope),
        }
        result = self.relay.exchange(member, token, request_id, payload)
        return decode_json(result["text"])

    def _provider(self, payload: dict, deadline: float) -> dict:
        """Forward exact native JSON only after the real ledger reserved exposure."""
        envelope = decode_json(payload["prompt"])
        if envelope.get("format") != FORMAT:
            raise RunRefused("Native envelope version refused")
        member = envelope["member"]
        snapshot = self.budget.ledger.snapshot()
        if (
            snapshot["unsettled_calls"] < 1
            or snapshot["exposure_micro_usd"]
            < self.policies[member].max_call_micro_usd
        ):
            raise RunRefused("Missing prior reservation")
        observation = {
            "member": member,
            "request_id": envelope["request_id"],
            "before_dispatch": snapshot,
        }
        self.observations.append(observation)
        self.budget.ledger.require_work(clock=self.budget.clock)
        remaining = min(5.0, deadline - self.budget.clock().monotonic)
        if remaining <= 0 or self.closed.is_set():
            raise RunRefused("Native dispatch deadline")
        with httpx.Client(
            trust_env=False, follow_redirects=False, timeout=remaining
        ) as client:
            with client.stream(
                "POST",
                self.upstream.base_url + self.paths[member],
                headers={
                    "Authorization": "Bearer fixture-only-not-a-provider-key"
                },
                json=envelope["body"],
            ) as response:
                response.raise_for_status()
                chunks = bytearray()
                for chunk in response.iter_bytes():
                    self.budget.ledger.require_work(clock=self.budget.clock)
                    if (
                        self.closed.is_set()
                        or len(chunks) + len(chunk) > MAX_RESPONSE
                    ):
                        raise RunRefused("Native response refused")
                    chunks.extend(chunk)
        usage = terminal_usage(
            bytes(chunks), self.dialects[member], payload["max_output_tokens"]
        )
        observation["usage"] = usage
        response_body = {
            "content_type": (
                "application/json"
                if self.dialects[member] == "hugin"
                else "text/event-stream"
            ),
            "body": chunks.decode("utf-8"),
        }
        return {
            "text": canonical(response_body),
            "output_tokens": usage["output_tokens"],
            "charge_micro_usd": SYNTHETIC_CHARGE_MICRO_USD,
        }

    def endpoint(self, member: str):
        """Expose one member-scoped base URL, not the upstream fake URL."""
        if self.server is None or member not in self.policies:
            raise RunRefused("Gateway is not serving this member")
        return SimpleNamespace(
            server=self.server,
            base_url=f"http://127.0.0.1:{self.server.server_port}/members/{member}/v1",
        )

    def __enter__(self):
        """Start only a private loopback test frontend."""
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                """Never log capability-bearing headers."""

            def do_POST(self):
                """Bind exact member route and capability before relay admission."""
                self.connection.settimeout(5)
                try:
                    member = next(
                        (
                            m
                            for m, p in owner.paths.items()
                            if self.path == f"/members/{m}/v1{p}"
                        ),
                        None,
                    )
                    if member is None:
                        raise RunRefused("Unknown native route")
                    size = int(self.headers.get("Content-Length", "0"))
                    if (
                        not 0 < size <= 1_000_000
                        or len(self.headers.get_all("Content-Length", [])) != 1
                        or len(self.headers.get_all("Authorization", [])) != 1
                        or len(self.headers.get_all("Idempotency-Key", [])) > 1
                        or self.headers.get("Transfer-Encoding")
                        or self.headers.get("Content-Encoding")
                    ):
                        raise RunRefused("Native request bound")
                    auth = self.headers.get("Authorization", "")
                    token = (
                        auth.removeprefix("Bearer ")
                        if auth.startswith("Bearer ")
                        else ""
                    )
                    body = decode_json(self.rfile.read(size).decode("utf-8"))
                    attempt = self.headers.get("Idempotency-Key") or str(
                        uuid4()
                    )
                    result = owner.exchange(member, token, attempt, body)
                    if owner.drop_after_settle:
                        owner.budget.ledger.fence(
                            "Known native result delivery lost"
                        )
                        self.close_connection = True
                        self.connection.close()
                        return
                    wire = result["body"].encode("utf-8")
                    try:
                        self.send_response(200)
                        self.send_header("Content-Type", result["content_type"])
                        self.send_header("Content-Length", str(len(wire)))
                        self.end_headers()
                        self.wfile.write(wire)
                    except OSError:
                        owner.budget.ledger.fence(
                            "Native client delivery unconfirmed"
                        )
                except Exception:
                    wire = b'{"error":{"message":"offline relay refused","type":"offline_relay_refused"}}'
                    self.send_response(403)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(wire)))
                    self.end_headers()
                    self.wfile.write(wire)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = False
        self.thread = threading.Thread(
            target=self.server.serve_forever, daemon=True
        )
        self.thread.start()
        return self

    def __exit__(self, *args):
        """Quiesce and join owned handlers; never reset or cancel the ledger."""
        self.closed.set()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
