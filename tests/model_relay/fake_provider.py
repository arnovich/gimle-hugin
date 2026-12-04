"""Deterministic loopback provider; no forwarding, credentials or model calls."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODEL = "fixture-model-not-admitted"
MARKER = "FIXTURE_TRANSPORT_COMPLETE"
TOOL_SCHEMA = {
    "type": "object",
    "properties": {
        "proof_ref": {
            "type": "string",
            "enum": ["fixture-missing", "fixture-a"],
        },
        "options": {
            "type": "object",
            "properties": {"include_source": {"type": "boolean"}},
            "required": ["include_source"],
            "additionalProperties": False,
        },
    },
    "required": ["proof_ref", "options"],
    "additionalProperties": False,
}


def evidence(proof_ref: str, options: dict) -> tuple[bool, dict]:
    """Return fixture error/success, never real proof or Taskvalet authority."""
    if proof_ref == "fixture-missing":
        return True, {"error": "fixture_missing", "fixture": True}
    if proof_ref == "fixture-a" and options == {"include_source": False}:
        return False, {"receipt": "fixture-receipt-a", "fixture": True}
    raise ValueError("unexpected_fixture_arguments")


class FakeProvider:
    """Serve at most three deterministic requests per native protocol."""

    def __init__(
        self,
        *,
        model: str = MODEL,
        fault: str | None = None,
        max_turns: int = 3,
    ) -> None:
        """Create only a loopback listener and bounded in-memory transcript."""
        self.requests: list[dict] = []
        self.errors: list[str] = []
        self.lock = threading.Lock()
        self.model = model
        self.fault = fault
        self.max_turns = max_turns
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                """Never log auth headers or request bodies."""

            def do_POST(self) -> None:
                """Serve only deterministic native model dialects."""
                self.connection.settimeout(5)
                try:
                    if self.path not in {
                        "/v1/chat/completions",
                        "/v1/responses",
                    }:
                        raise ValueError("unexpected_route")
                    if (
                        self.headers.get("Authorization")
                        != "Bearer fixture-only-not-a-provider-key"
                    ):
                        raise ValueError("unexpected_auth")
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= 1_000_000:
                        raise ValueError("request_bound")
                    body = json.loads(self.rfile.read(size))
                    with owner.lock:
                        turn = 1 + sum(
                            r["path"] == self.path for r in owner.requests
                        )
                        if (
                            turn > owner.max_turns
                            or body.get("model") != owner.model
                        ):
                            raise ValueError("model_or_call_bound")
                        owner.requests.append({"path": self.path, "body": body})
                    tool = owner.validate(body, turn)
                    if owner.fault == "disconnect":
                        self.close_connection = True
                        self.connection.close()
                        return
                    if self.path == "/v1/chat/completions":
                        native = owner.chat(turn, tool)
                        if owner.fault == "missing_usage":
                            native.pop("usage")
                        elif owner.fault == "invalid_usage":
                            native["usage"]["completion_tokens"] = True
                        raw = json.dumps(native).encode()
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(raw)))
                        self.end_headers()
                        self.wfile.write(raw)
                    else:
                        self.send_response(200)
                        self.send_header("Content-Type", "text/event-stream")
                        self.send_header("Connection", "close")
                        self.end_headers()
                        events = owner.responses(turn, tool)
                        if owner.fault == "truncated_stream":
                            events.pop()
                        elif owner.fault == "missing_usage":
                            events[-1]["response"].pop("usage")
                        elif owner.fault == "invalid_usage":
                            events[-1]["response"]["usage"][
                                "output_tokens"
                            ] = True
                        elif owner.fault == "incomplete":
                            events[-1]["type"] = "response.incomplete"
                            events[-1]["response"]["status"] = "incomplete"
                            events[-1]["response"]["incomplete_details"] = {
                                "reason": "max_output_tokens"
                            }
                        for number, item in enumerate(events):
                            item["sequence_number"] = number
                            wire = (
                                "event: "
                                + item["type"]
                                + "\ndata: "
                                + json.dumps(item)
                                + "\n\n"
                            )
                            self.wfile.write(wire.encode())
                            self.wfile.flush()
                        self.close_connection = True
                except Exception as error:
                    known = {
                        "unexpected_route",
                        "unexpected_auth",
                        "request_bound",
                        "model_or_call_bound",
                        "schema_changed",
                        "missing_fixture_tool",
                        "missing_error_feedback",
                        "missing_success_feedback",
                        "unexpected_native_tool_count",
                        "missing_native_feedback",
                        "native_feedback_changed",
                        "native_schema_changed",
                        "missing_scoped_tool",
                    }
                    owner.errors.append(
                        str(error)
                        if str(error) in known
                        else type(error).__name__
                    )
                    self.send_error(400, "fixture_contract_failed")

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(
            target=self.server.serve_forever,
            kwargs={"poll_interval": 0.02},
            daemon=True,
        )

    @property
    def base_url(self) -> str:
        """Expose only the exact localhost fake-provider origin."""
        return f"http://127.0.0.1:{self.server.server_port}/v1"

    def __enter__(self) -> "FakeProvider":
        """Start the test listener, never a production service."""
        self.thread.start()
        return self

    def __exit__(self, *args) -> None:
        """Stop and join only this owned test listener."""
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    @staticmethod
    def validate(body: dict, turn: int) -> dict:
        """Require schema preservation and actual tool feedback before replying."""
        candidates = []

        def visit(tools, namespace=None):
            for tool in tools:
                if tool.get("type") == "namespace":
                    visit(tool["tools"], tool["name"])
                    continue
                item = tool.get("function", tool)
                if item.get("name", "").endswith("fixture_evidence"):
                    if item.get("parameters") != TOOL_SCHEMA:
                        raise ValueError("schema_changed")
                    candidates.append(
                        {"name": item["name"], "namespace": namespace}
                    )

        visit(body["tools"])
        if len(candidates) != 1:
            raise ValueError("missing_fixture_tool")
        for number in range(1, turn):
            error, expected = evidence(
                "fixture-missing" if number == 1 else "fixture-a",
                {"include_source": False},
            )
            call_id = f"call_fixture_{number}"
            if "messages" in body:
                matches = [
                    m
                    for m in body["messages"]
                    if m.get("role") == "tool"
                    and m.get("tool_call_id") == call_id
                ]
                if len(matches) != 1:
                    raise ValueError("missing_error_feedback")
                texts = {
                    p.get("text")
                    for p in matches[0]["content"]
                    if p.get("type") == "text"
                }
                required = {
                    f"{key}: {value}"
                    for key, value in {**expected, "is_error": error}.items()
                }
                if not required <= texts:
                    raise ValueError("missing_error_feedback")
            else:
                matches = [
                    m
                    for m in body["input"]
                    if m.get("type") == "function_call_output"
                    and m.get("call_id") == call_id
                ]
                if len(matches) != 1:
                    raise ValueError("missing_error_feedback")
                decoded = []
                for part in matches[0]["output"]:
                    if part.get("type") == "input_text":
                        try:
                            decoded.append(json.loads(part["text"]))
                        except json.JSONDecodeError:
                            pass  # Native timing text is not a result payload.
                if decoded != [expected]:
                    raise ValueError("missing_error_feedback")
        return candidates[0]

    @staticmethod
    def arguments(turn: int) -> str:
        """Request one missing fixture, then the valid fixture."""
        return json.dumps(
            {
                "proof_ref": "fixture-missing" if turn == 1 else "fixture-a",
                "options": {"include_source": False},
            }
        )

    def chat(self, turn: int, tool: dict) -> dict:
        """Return native Chat Completions JSON with deterministic usage."""
        message = {
            "role": "assistant",
            "content": MARKER if turn == 3 else None,
        }
        if turn < 3:
            message["tool_calls"] = [
                {
                    "id": f"call_fixture_{turn}",
                    "type": "function",
                    "function": {
                        "name": tool["name"],
                        "arguments": self.arguments(turn),
                    },
                }
            ]
        return {
            "id": f"chatcmpl_fixture_{turn}",
            "object": "chat.completion",
            "created": 1,
            "model": self.model,
            "choices": [
                {
                    "index": 0,
                    "message": message,
                    "finish_reason": "stop" if turn == 3 else "tool_calls",
                }
            ],
            "usage": {
                "prompt_tokens": 60,
                "completion_tokens": 12,
                "total_tokens": 72,
            },
        }

    def responses(self, turn: int, tool: dict) -> list[dict]:
        """Return genuine Responses SSE event structures, not host-wire frames."""
        if turn < 3:
            item = {
                "id": f"fc_fixture_{turn}",
                "type": "function_call",
                "call_id": f"call_fixture_{turn}",
                "name": tool["name"],
                "arguments": self.arguments(turn),
                "status": "completed",
            }
            if tool["namespace"] is not None:
                item["namespace"] = tool["namespace"]
            events = [
                {
                    "type": "response.output_item.added",
                    "output_index": 0,
                    "item": {**item, "arguments": "", "status": "in_progress"},
                },
                {
                    "type": "response.function_call_arguments.delta",
                    "item_id": item["id"],
                    "output_index": 0,
                    "delta": item["arguments"],
                },
                {
                    "type": "response.function_call_arguments.done",
                    "item_id": item["id"],
                    "output_index": 0,
                    "arguments": item["arguments"],
                },
            ]
        else:
            part = {"type": "output_text", "text": MARKER, "annotations": []}
            item = {
                "id": "msg_fixture_3",
                "type": "message",
                "role": "assistant",
                "status": "completed",
                "content": [part],
            }
            events = [
                {
                    "type": "response.output_item.added",
                    "output_index": 0,
                    "item": {**item, "content": [], "status": "in_progress"},
                },
                {
                    "type": "response.content_part.added",
                    "item_id": item["id"],
                    "output_index": 0,
                    "content_index": 0,
                    "part": {**part, "text": ""},
                },
                {
                    "type": "response.output_text.delta",
                    "item_id": item["id"],
                    "output_index": 0,
                    "content_index": 0,
                    "delta": MARKER,
                },
                {
                    "type": "response.output_text.done",
                    "item_id": item["id"],
                    "output_index": 0,
                    "content_index": 0,
                    "text": MARKER,
                },
                {
                    "type": "response.content_part.done",
                    "item_id": item["id"],
                    "output_index": 0,
                    "content_index": 0,
                    "part": part,
                },
            ]
        response = {
            "id": f"resp_fixture_{turn}",
            "object": "response",
            "created_at": 1,
            "status": "completed",
            "model": self.model,
            "output": [item],
            "usage": {
                "input_tokens": 60,
                "output_tokens": 12,
                "total_tokens": 72,
                "input_tokens_details": {"cached_tokens": 0},
                "output_tokens_details": {"reasoning_tokens": 0},
            },
        }
        return [
            {
                "type": "response.created",
                "response": {**response, "status": "in_progress", "output": []},
            },
            *events,
            {
                "type": "response.output_item.done",
                "output_index": 0,
                "item": item,
            },
            {"type": "response.completed", "response": response},
        ]
