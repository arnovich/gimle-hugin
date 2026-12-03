"""Real Taskvalet coordination, distinct actors and unmodified owner queue."""

import os
import sys

import pytest

pytest.importorskip("taskvalet")


def test_scoped_members_refuse_foreign_and_released_claims(coordination_trial):
    """The real guarded provider cannot switch tasks or reuse a released claim."""
    trial = coordination_trial
    member = trial.members["a_hugin"]
    before = trial.fixture.store.snapshot().revision
    denied = member.invoke_result(
        "taskvalet_finding",
        {
            "task": trial.tasks["b_coding"],
            "kind": "conjecture",
            "text": "foreign",
        },
    )
    assert denied["is_error"]
    assert trial.fixture.store.snapshot().revision == before
    denied = member.invoke_result(
        "taskvalet_compute_submit",
        {"task": trial.tasks["a_hugin"], "source": ""},
    )
    assert denied["is_error"]
    assert trial.fixture.store.snapshot().revision == before
    from uuid import uuid4

    trial.fixture.post(
        trial.fixture.owner,
        "/commands",
        {
            "action": "release",
            "task": trial.tasks["a_hugin"],
            "text": "Offline stale-claim regression.",
            "revision": trial.fixture.store.snapshot().revision,
            "request_id": str(uuid4()),
        },
    )
    before = trial.fixture.store.snapshot().revision
    denied = member.invoke_result(
        "taskvalet_finding",
        {"task": trial.tasks["a_hugin"], "kind": "conjecture", "text": "stale"},
    )
    assert denied["is_error"]
    assert trial.fixture.store.snapshot().revision == before


def test_cli_schema_projection_preserves_authority_fields():
    """Dropped model hints cannot drop binding enums or nested closed schemas."""
    from .coordination_native import codex_schema

    schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "title": {"type": "string", "minLength": 1},
            "task": {"type": "string", "enum": ["exact-task"]},
        },
        "required": ["task", "title"],
        "title": "Fixture",
    }
    assert codex_schema(schema) == {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "title": {"type": "string"},
            "task": {"type": "string", "enum": ["exact-task"]},
        },
        "required": ["task", "title"],
    }


def test_real_coordination_plan_preserves_attribution_and_queue(
    coordination_trial,
):
    """Exercise the scenario's actual APIs before adding native runtime transport."""
    trial = coordination_trial
    for role in trial.roles:
        while (step := trial.next_step(role)) is not None:
            name, arguments = step
            result = trial.members[role].invoke_result(name, arguments)
            assert not result["is_error"], result
    report = trial.report()
    assert report["selected_only"] and report["owner_queue_unchanged"]
    assert report["cross_team_reuse"]
    assert report["members"] == 5
    assert len(set(report["actors"].values())) == 5
    assert report["synthetic_checker"] and not report["formal_verification"]


@pytest.mark.skipif(
    sys.platform != "darwin"
    or os.environ.get("TASK004_NATIVE_TRANSPORT") != "1",
    reason="Explicit pinned native runtime opt-in required",
)
def test_native_mixed_team_coordination(coordination_trial, tmp_path):
    """Actual Hugin and Codex loops publish, reuse, review and select via Taskvalet."""
    from .coordination_native import run_native_trial

    result = run_native_trial(coordination_trial, tmp_path / "native")
    assert result["selected_only"] and result["owner_queue_unchanged"]
    assert result["cross_team_reuse"] and result["all_initial_tasks_in_review"]
    assert result["actual_model_spend_usd"] == 0
    assert result["ledger"]["unsettled_calls"] == 0
    assert result["ledger"]["state"] == "cancelled"


@pytest.mark.parametrize(
    "fault",
    [
        None,
        "exit",
        "url",
        "missing_tool",
        "task",
        "tool_failed",
        "completed",
        "truncated",
        "extra_error",
        "missing_failure",
    ],
)
def test_review_stop_verdict_refuses_unrelated_failures(
    review_stop_events, fault
):
    """A runtime crash or malformed terminal output cannot count as controlled stop."""
    import json

    from .coordination_native import review_stop_output

    url, events = review_stop_events
    code = 1
    if fault == "exit":
        code = -9
    elif fault == "url":
        url += "/other"
    elif fault == "missing_tool":
        events.pop(2)
    elif fault == "task":
        events[2]["item"]["arguments"]["task"] = "foreign"
    elif fault == "tool_failed":
        events[2]["item"]["status"] = "failed"
    elif fault == "completed":
        events[-1] = {"type": "turn.completed"}
    elif fault == "extra_error":
        events.insert(-1, {"type": "error", "message": "other"})
    elif fault == "missing_failure":
        events.pop()
    stdout = "\n".join(json.dumps(event) for event in events)
    if fault == "truncated":
        stdout += "\n{"
    assert review_stop_output(stdout, code, url, "exact-task") is (
        fault is None
    )


@pytest.mark.parametrize(
    "field", ["source", "original_author", "original_job", "author"]
)
def test_cross_team_report_rejects_misattributed_copies(
    coordination_trial, field
):
    """Opaque contribution text must match its original checked source and actor."""
    import json

    trial = coordination_trial
    for role in trial.roles:
        while (step := trial.next_step(role)) is not None:
            assert not trial.members[role].invoke_result(*step)["is_error"]
    contribution = trial.contributions["a_coding"]
    if field == "author":
        contribution["author"] = "fixture/wrong-actor"
    else:
        text, payload = contribution["data"]["text"].split("\n", 1)
        content = json.loads(payload)
        content[field] = "wrong-value"
        contribution["data"]["text"] = text + "\n" + json.dumps(content)
    with pytest.raises(AssertionError):
        trial.report()
