"""The reusable Hugin member stops at Review through the real native Session."""

import time

import pytest


def test_member_finishes_after_review_without_another_model_call(
    hugin_environment,
):
    """Stop native reasoning after the real scoped Review tool succeeds."""
    from gimle.hugin.integrations.bounded_member import run_taskvalet_member

    calls = []

    class Tools:
        def definitions(self):
            return [
                {
                    "name": "taskvalet_result",
                    "description": "Request Review",
                    "input_schema": {
                        "type": "object",
                        "properties": {
                            "task": {"type": "string"},
                            "text": {"type": "string"},
                        },
                        "required": ["task", "text"],
                        "additionalProperties": False,
                    },
                }
            ]

        def invoke_result(self, name, arguments):
            calls.append((name, arguments))
            return {
                "is_error": False,
                "content": {"task": "assignment", "stage": "review"},
            }

    model_calls = []

    def completion(**kwargs):
        model_calls.append(kwargs)
        assert len(model_calls) == 1
        return {
            "role": "assistant",
            "content": {"task": "assignment", "text": "Ready for Review."},
            "tool_call": "taskvalet_result",
            "tool_call_id": "review-call",
        }

    result = run_taskvalet_member(
        Tools(),
        environment=hugin_environment,
        completion=completion,
        model="synthetic-only",
        instructions="Use scoped tools.",
        task="assignment",
        max_llm_calls=2,
        deadline=time.monotonic() + 10,
    )
    assert result["review_observed"] and result["calls"] == 1
    assert calls[0][0] == "taskvalet_result" and len(model_calls) == 1


def test_member_refuses_expired_deadline_before_transport(hugin_environment):
    """Refuse the original cutoff before discovering tools or calling a model."""
    from gimle.hugin.integrations.bounded_member import run_taskvalet_member

    class Tools:
        def definitions(self):
            raise AssertionError("No tools after deadline")

    with pytest.raises(ValueError):
        run_taskvalet_member(
            Tools(),
            environment=hugin_environment,
            completion=lambda **_: None,
            model="synthetic-only",
            instructions="Scoped.",
            task="assignment",
            max_llm_calls=2,
            deadline=time.monotonic() - 1,
        )


@pytest.mark.parametrize("malformed", [False, True])
def test_member_never_reasons_again_after_unknown_tool_delivery(
    hugin_environment,
    malformed,
):
    """Fence further native reasoning when a tool outcome is unknown."""
    from gimle.hugin.integrations.bounded_member import run_taskvalet_member

    class Tools:
        def definitions(self):
            return [
                {
                    "name": "taskvalet_result",
                    "description": "Request Review",
                    "input_schema": {
                        "type": "object",
                        "properties": {"task": {"type": "string"}},
                        "required": ["task"],
                        "additionalProperties": False,
                    },
                }
            ]

        def invoke_result(self, name, arguments):
            if malformed:
                return {"is_error": False, "content": None}
            raise RuntimeError("Synthetic outcome unknown")

    calls = []

    def completion(**kwargs):
        calls.append(kwargs)
        assert len(calls) == 1
        return {
            "role": "assistant",
            "content": {"task": "assignment"},
            "tool_call": "taskvalet_result",
            "tool_call_id": "unknown-call",
        }

    with pytest.raises(RuntimeError, match="reconciliation"):
        run_taskvalet_member(
            Tools(),
            environment=hugin_environment,
            completion=completion,
            model="synthetic-only",
            instructions="Use scoped tools.",
            task="assignment",
            max_llm_calls=2,
            deadline=time.monotonic() + 30,
        )
    assert len(calls) == 1
