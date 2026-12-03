"""Executable fixture contract only; no sockets, claims, ledger or provider.

This provisional reference makes proposed wire examples adversarially testable.
It is not a production relay implementation or an authority/cost validator.
"""

import json
import math
import re
import struct
from typing import Any

VERSION = "taskvalet.model-relay/2"
MAX_FRAME_BYTES = 2_000_000
MAX_DEPTH = 24
MAX_INTEGER = 2**53 - 1
DIALECTS = {"openai-chat/fixture-v1", "openai-responses/fixture-v1"}
FIELDS = {
    "open": {
        "type",
        "protocol",
        "run_digest",
        "member",
        "capability",
        "client_nonce",
        "dialect",
        "schema_sha256",
        "body",
    },
    "accepted": {
        "type",
        "attempt_id",
        "payload_sha256",
        "reserved_micro_usd",
        "deadline_ms",
    },
    "event": {"type", "attempt_id", "sequence", "payload"},
    "terminal": {
        "type",
        "attempt_id",
        "last_sequence",
        "status",
        "result",
        "usage_valid",
        "settled",
        "receipt_sha256",
    },
    "error": {
        "type",
        "attempt_id",
        "code",
        "phase",
        "reservation_state",
    },
}


class ContractError(ValueError):
    """Give constant diagnostics without reflecting private fixture material."""

    def __init__(self) -> None:
        """Initialize a sanitized error."""
        super().__init__("invalid_relay_fixture")


def _require(condition: bool) -> None:
    if not condition:
        raise ContractError()


def _integer(value: Any, minimum: int = 0) -> None:
    _require(type(value) is int and minimum <= value <= MAX_INTEGER)


def _identifier(value: Any) -> None:
    _require(
        type(value) is str
        and re.fullmatch(r"[a-zA-Z0-9._-]{1,128}", value) is not None
    )


def _digest(value: Any) -> None:
    _require(
        type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value) is not None
    )


def _json_tree(value: Any, depth: int = 0) -> None:
    _require(depth <= MAX_DEPTH)
    if value is None or type(value) is bool:
        return
    if type(value) is str:
        value.encode("utf-8")
    elif type(value) is int:
        _require(abs(value) <= MAX_INTEGER)
    elif type(value) is float:
        _require(math.isfinite(value))
    elif type(value) is list:
        for item in value:
            _json_tree(item, depth + 1)
    elif type(value) is dict:
        for key, item in value.items():
            _require(type(key) is str)
            key.encode("utf-8")
            _json_tree(item, depth + 1)
    else:
        raise ContractError()


def _validate(frame: Any) -> None:
    _json_tree(frame)
    _require(type(frame) is dict and type(frame.get("type")) is str)
    kind = frame["type"]
    _require(kind in FIELDS and set(frame) == FIELDS[kind])
    if kind == "open":
        _require(frame["protocol"] == VERSION)
        _require(frame["dialect"] in DIALECTS)
        _digest(frame["run_digest"])
        _digest(frame["schema_sha256"])
        _identifier(frame["member"])
        _identifier(frame["client_nonce"])
        _require(
            type(frame["capability"]) is str
            and 32 <= len(frame["capability"]) <= 256
        )
        _require(type(frame["body"]) is dict)
        return
    if kind == "error":
        if frame["attempt_id"] is not None:
            _identifier(frame["attempt_id"])
        _require(frame["code"] in {"policy_refused", "upstream_unknown"})
        _require(frame["phase"] in {"pre_send", "sent_or_unknown"})
        _require(frame["reservation_state"] in {"unallocated", "retained"})
        if frame["reservation_state"] == "unallocated":
            _require(frame["attempt_id"] is None)
        else:
            _require(frame["attempt_id"] is not None)
        if frame["phase"] == "sent_or_unknown":
            _require(
                frame["attempt_id"] is not None
                and frame["reservation_state"] == "retained"
            )
        return
    _identifier(frame["attempt_id"])
    if kind == "accepted":
        _digest(frame["payload_sha256"])
        _integer(frame["reserved_micro_usd"], 1)
        _integer(frame["deadline_ms"], 1)
    elif kind == "event":
        _integer(frame["sequence"], 1)
        _require(type(frame["payload"]) is dict)
    else:
        _integer(frame["last_sequence"])
        _require(frame["status"] in {"completed", "incomplete", "failed"})
        _require(type(frame["result"]) is dict)
        _require(type(frame["usage_valid"]) is bool)
        _require(type(frame["settled"]) is bool)
        _require(not frame["settled"] or frame["usage_valid"])
        _digest(frame["receipt_sha256"])


def encode_frame(frame: dict, *, max_bytes: int = MAX_FRAME_BYTES) -> bytes:
    """Encode one bounded provisional host envelope, not a native API schema."""
    try:
        _validate(frame)
        body = json.dumps(
            frame, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
        _require(0 < len(body) <= max_bytes <= MAX_FRAME_BYTES)
        return struct.pack(">I", len(body)) + body
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise ContractError() from None


def _unique(pairs: list[tuple[str, Any]]) -> dict:
    result = {}
    for key, value in pairs:
        _require(key not in result)
        result[key] = value
    return result


def _invalid_constant(value: str) -> None:
    raise ContractError()


def decode_frame(raw: bytes, *, max_bytes: int = MAX_FRAME_BYTES) -> dict:
    """Refuse partial/extra bytes, ambiguous JSON and invalid envelopes."""
    try:
        _require(type(raw) is bytes and len(raw) >= 4)
        length = struct.unpack(">I", raw[:4])[0]
        _require(0 < length <= max_bytes <= MAX_FRAME_BYTES)
        _require(len(raw) == length + 4)
        frame = json.loads(
            raw[4:].decode("utf-8"),
            object_pairs_hook=_unique,
            parse_constant=_invalid_constant,
        )
        _validate(frame)
        return frame
    except (TypeError, ValueError, UnicodeError, RecursionError):
        raise ContractError() from None


def validate_response(
    frames: list[dict],
    *,
    max_events: int = 256,
    max_total_bytes: int = 8_000_000,
) -> None:
    """Check fixture ordering only; never authorize dispatch or settlement."""
    _require(bool(frames))
    total = sum(len(encode_frame(frame)) for frame in frames)
    _require(total <= max_total_bytes)
    first = frames[0]
    if first["type"] == "error":
        _require(len(frames) == 1 and first["phase"] == "pre_send")
        return
    _require(first["type"] == "accepted")
    attempt = first["attempt_id"]
    sequence = 0
    done = False
    for frame in frames[1:]:
        _require(not done and frame["attempt_id"] == attempt)
        if frame["type"] == "event":
            sequence += 1
            _require(frame["sequence"] == sequence <= max_events)
        elif frame["type"] == "terminal":
            _require(frame["last_sequence"] == sequence)
            done = True
        elif frame["type"] == "error":
            _require(frame["reservation_state"] == "retained")
            _require(sequence == 0 or frame["phase"] == "sent_or_unknown")
            done = True
        else:
            raise ContractError()
    _require(done)
