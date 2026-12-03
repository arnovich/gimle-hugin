"""Adversarial fixtures for the proposed wire, not live relay coverage."""

import copy
import struct

import pytest

from .reference_contract import (
    ContractError,
    decode_frame,
    encode_frame,
    validate_response,
)


def test_native_conversations_survive_frames(open_frame, relay_examples):
    """Preserve nested schemas, tool identity, results and reasoning items."""
    for example in relay_examples["examples"]:
        for request in example["requests"]:
            frame = {
                **open_frame,
                "dialect": example["dialect"],
                "body": request,
            }
            assert decode_frame(encode_frame(frame)) == frame
        for event in example["native_events"]:
            frame = {
                "type": "event",
                "attempt_id": "fixture-attempt",
                "sequence": 1,
                "payload": event,
            }
            assert decode_frame(encode_frame(frame))["payload"] == event


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("protocol", "taskvalet.model-relay/1"),
        ("dialect", "anthropic-messages/unqualified"),
        ("run_digest", "not-a-digest"),
        ("schema_sha256", "A" * 64),
        ("member", ""),
        ("client_nonce", "x" * 129),
        ("capability", "short"),
        ("body", []),
    ],
)
def test_invalid_open_fields_refused(open_frame, field, value):
    """Reject version, scope and type drift before future admission."""
    open_frame[field] = value
    with pytest.raises(ContractError, match="^invalid_relay_fixture$"):
        encode_frame(open_frame)


@pytest.mark.parametrize("field", ["actor", "price", "deadline", "claim"])
def test_body_cannot_add_host_envelope_authority(open_frame, field):
    """Unknown authority fields cannot enter the host envelope."""
    open_frame[field] = "untrusted"
    with pytest.raises(ContractError):
        encode_frame(open_frame)


@pytest.mark.parametrize(
    "body",
    [
        b'{"type":"open","type":"event"}',
        b'{"nested":{"key":1,"key":2}}',
        b'{"value":NaN}',
        b'{"value":Infinity}',
        b'{"value":1e999}',
        b'{"value":"\xff"}',
        b'{"value":"\\ud800"}',
        b"[]",
    ],
)
def test_non_json_or_ambiguous_body_refused(body):
    """Reject nonfinite, duplicate, invalid Unicode and non-object records."""
    with pytest.raises(ContractError):
        decode_frame(struct.pack(">I", len(body)) + body)


@pytest.mark.parametrize("corruption", ["short", "truncated", "extra", "zero"])
def test_exact_length_prefix_required(open_frame, corruption):
    """A partial frame or a concatenated frame cannot be accepted as one."""
    raw = encode_frame(open_frame)
    changed = {
        "short": raw[:3],
        "truncated": raw[:-1],
        "extra": raw + b"x",
        "zero": b"\x00\x00\x00\x00",
    }[corruption]
    with pytest.raises(ContractError):
        decode_frame(changed)


def test_size_and_depth_limits(open_frame):
    """Bound UTF-8 bytes and recursive native payloads."""
    raw = encode_frame(open_frame)
    with pytest.raises(ContractError):
        decode_frame(raw, max_bytes=len(raw) - 5)
    open_frame["body"] = {"text": "\u00e9" * 100}
    with pytest.raises(ContractError):
        encode_frame(open_frame, max_bytes=200)
    nested = {}
    for _ in range(30):
        nested = {"nested": nested}
    open_frame["body"] = nested
    with pytest.raises(ContractError):
        encode_frame(open_frame)


def test_valid_response_and_confirmed_incomplete(response_frames):
    """Incomplete output can settle only when independently confirmed."""
    validate_response(response_frames)
    response_frames[-1].update(usage_valid=True, settled=True)
    validate_response(response_frames)


@pytest.mark.parametrize(
    "fault",
    [
        "foreign_attempt",
        "duplicate_sequence",
        "gap",
        "wrong_terminal",
        "missing_terminal",
        "after_terminal",
        "unknown_usage_settled",
        "boolean_sequence",
        "boolean_money",
        "too_many",
        "too_large",
    ],
)
def test_response_sequence_and_settlement_refusals(response_frames, fault):
    """Partial/reordered streams and unconfirmed usage cannot look settled."""
    frames = copy.deepcopy(response_frames)
    limits = {}
    if fault == "foreign_attempt":
        frames[1]["attempt_id"] = "foreign"
    elif fault == "duplicate_sequence":
        frames.insert(2, copy.deepcopy(frames[1]))
    elif fault == "gap":
        frames[1]["sequence"] = 2
    elif fault == "wrong_terminal":
        frames[-1]["last_sequence"] = 2
    elif fault == "missing_terminal":
        frames.pop()
    elif fault == "after_terminal":
        frames.append(copy.deepcopy(frames[1]))
    elif fault == "unknown_usage_settled":
        frames[-1]["settled"] = True
    elif fault == "boolean_sequence":
        frames[1]["sequence"] = True
    elif fault == "boolean_money":
        frames[0]["reserved_micro_usd"] = True
    elif fault == "too_many":
        limits["max_events"] = 0
    elif fault == "too_large":
        limits["max_total_bytes"] = 10
    with pytest.raises(ContractError):
        validate_response(frames, **limits)


def test_error_diagnostic_does_not_echo_payload(open_frame):
    """Reject fixture data without reflecting capabilities or private text."""
    open_frame["private credential"] = "never-echo-this"
    with pytest.raises(ContractError) as caught:
        encode_frame(open_frame)
    assert str(caught.value) == "invalid_relay_fixture"
    assert caught.value.__cause__ is None


def test_pre_send_refusal_and_uncertain_upstream_error(response_frames):
    """Errors distinguish unallocated rejection from retained exposure."""
    denied = {
        "type": "error",
        "attempt_id": None,
        "code": "policy_refused",
        "phase": "pre_send",
        "reservation_state": "unallocated",
    }
    validate_response([denied])
    lost = {
        "type": "error",
        "attempt_id": response_frames[0]["attempt_id"],
        "code": "upstream_unknown",
        "phase": "sent_or_unknown",
        "reservation_state": "retained",
    }
    validate_response(response_frames[:-1] + [lost])
    lost["reservation_state"] = "unallocated"
    with pytest.raises(ContractError):
        validate_response(response_frames[:-1] + [lost])


def test_unknown_send_after_native_event_cannot_be_pre_send(response_frames):
    """A native event cannot later be labelled as a no-send error."""
    error = {
        "type": "error",
        "attempt_id": response_frames[0]["attempt_id"],
        "code": "policy_refused",
        "phase": "pre_send",
        "reservation_state": "retained",
    }
    with pytest.raises(ContractError):
        validate_response(response_frames[:-1] + [error])


def test_unallocated_error_cannot_claim_an_attempt():
    """Never present an unallocated denial as a durable attempt receipt."""
    with pytest.raises(ContractError):
        encode_frame(
            {
                "type": "error",
                "attempt_id": "invented-attempt",
                "code": "policy_refused",
                "phase": "pre_send",
                "reservation_state": "unallocated",
            }
        )


def test_huge_length_and_native_fraction(open_frame):
    """Reject absurd length declarations while preserving native sampling."""
    with pytest.raises(ContractError):
        decode_frame(b"\xff\xff\xff\xff")
    open_frame["body"] = {"temperature": 0.25, "text": "\u03b1"}
    assert decode_frame(encode_frame(open_frame)) == open_frame


def test_retained_error_requires_its_allocated_attempt():
    """Retained exposure must remain inspectable under an existing attempt."""
    error = {
        "type": "error",
        "attempt_id": None,
        "code": "policy_refused",
        "phase": "pre_send",
        "reservation_state": "retained",
    }
    with pytest.raises(ContractError):
        validate_response([error])
    error["attempt_id"] = "allocated-attempt"
    validate_response([error])
