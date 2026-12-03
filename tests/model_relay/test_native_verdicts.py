"""Pure regressions for native evidence verdicts; no process or listener."""

import json

import pytest

from .codex_fixture import completed_output
from .fake_provider import MARKER, FakeProvider


def test_structured_native_feedback(native_feedback_body):
    """Both dialects preserve the actual call-result associations."""
    assert (
        FakeProvider.validate(native_feedback_body, 3)["name"]
        == "fixture_evidence"
    )


@pytest.mark.parametrize(
    "fault", ["wrong_id", "ordinary_message", "missing", "duplicate"]
)
def test_fake_provider_refuses_misassociated_feedback(
    native_feedback_body, fault
):
    """Incidental strings cannot substitute for an actual tool-result item."""
    body = native_feedback_body
    key = "messages" if "messages" in body else "input"
    item = body[key][0]
    if fault == "wrong_id":
        item["tool_call_id" if key == "messages" else "call_id"] = "wrong"
    elif fault == "ordinary_message":
        body[key][0] = {"role": "user", "content": json.dumps(item)}
    elif fault == "missing":
        body[key].pop(0)
    else:
        body[key].append(item.copy())
    with pytest.raises(ValueError):
        FakeProvider.validate(body, 3)


def test_codex_completion_requires_assistant_and_successful_turn():
    """The prompt or a tool output cannot impersonate final completion."""
    message = {
        "type": "item.completed",
        "item": {"type": "agent_message", "text": MARKER},
    }
    done = {"type": "turn.completed", "usage": {}}

    def wire(events):
        return "\n".join(json.dumps(event) for event in events)

    assert completed_output(wire([message, done]))
    assert not completed_output(wire([message]))
    assert not completed_output(wire([{"type": "debug", "text": MARKER}, done]))
    assert not completed_output(wire([done, message]))
    assert not completed_output(wire([message, {"type": "turn.failed"}]))
