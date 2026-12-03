"""A terminal usage report must belong to the admitted native response."""

import importlib

import pytest

pytest.importorskip("taskvalet")
RunRefused = importlib.import_module("taskvalet.swarm_run").RunRefused
terminal_usage = importlib.import_module(
    ".metered_gateway", __package__
).terminal_usage


def test_complete_native_usage(native_terminal_record):
    """Check complete native usage."""
    f = native_terminal_record
    assert terminal_usage(f.encode(), f.member, 128) == {
        "input_tokens": 60,
        "output_tokens": 12,
        "total_tokens": 72,
    }


@pytest.mark.parametrize(
    "fault",
    [
        "wrong_model",
        "missing_usage",
        "bad_total",
        "unknown_category",
        "boolean_output",
    ],
)
def test_untrusted_native_usage_is_never_settled(native_terminal_record, fault):
    """Check untrusted native usage is never settled."""
    f = native_terminal_record
    if fault == "wrong_model":
        f.value["model"] = "outside-contract"
    elif fault == "missing_usage":
        f.value.pop("usage")
    elif fault == "bad_total":
        f.value["usage"]["total_tokens"] += 1
    elif fault == "unknown_category":
        f.value["usage"]["unknown_paid_category"] = 1
    else:
        f.value["usage"][
            "completion_tokens" if f.member == "hugin" else "output_tokens"
        ] = True
    with pytest.raises(RunRefused):
        terminal_usage(f.encode(), f.member, 128)


def test_nonterminal_chat_or_foreign_sse_identity(native_terminal_record):
    """Check nonterminal chat or foreign sse identity."""
    f = native_terminal_record
    if f.member == "hugin":
        f.value["choices"][0]["finish_reason"] = None
    else:
        f.value["id"] = "foreign-response"
    with pytest.raises(RunRefused):
        terminal_usage(f.encode(), f.member, 128)
