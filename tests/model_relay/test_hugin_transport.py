"""Managed completion bindings must bypass ambient model discovery."""

import os

import pytest

from gimle.hugin.agent.session import Session


def test_managed_completion_is_session_scoped(hugin_environment, monkeypatch):
    """Use explicit transport and refuse ambient discovery for managed sessions."""
    from gimle.hugin.llm import completion

    def forbidden(*args, **kwargs):
        raise AssertionError("ambient discovery or credential loading")

    monkeypatch.setattr(completion, "get_model_registry", forbidden)
    monkeypatch.setattr(completion, "ensure_credentials_loaded", forbidden)
    calls = []

    def transport(**kwargs):
        calls.append(kwargs)
        return {"role": "assistant", "content": "fixture complete"}

    with Session(hugin_environment, completion=transport) as session:
        result = session.complete("system", [], [], "fixture-model")
        assert result["content"] == "fixture complete"
        assert calls[0]["llm_model"] == "fixture-model"
        record = session.to_dict()
        assert record["managed_completion"] is True
        assert "completion" not in record
        with Session.from_dict(record, hugin_environment) as restored:
            with pytest.raises(
                RuntimeError, match="requires explicit rebinding"
            ):
                restored.complete("system", [], [], "fixture-model")
            restored.bind_completion(transport)
            restored.complete("system", [], [], "fixture-model")
        assert len(calls) == 2


def test_unbound_managed_session_cannot_fall_back(hugin_environment):
    """A separately created managed session has no inherited authority."""
    with Session(hugin_environment, managed_completion=True) as session:
        with pytest.raises(RuntimeError, match="requires explicit rebinding"):
            session.complete("system", [], [], "fixture-model")


@pytest.mark.skipif(
    os.environ.get("TASK004_NATIVE_TRANSPORT") != "1",
    reason="Explicit native fixture opt-in required",
)
def test_native_session_sdk_tool_error_and_recovery(
    hugin_environment, fake_provider, monkeypatch, tmp_path
):
    """Run actual Session/AskOracle/SDK/ToolCall/ToolResult, not a driver stub."""
    import openai

    from gimle.hugin.agent.config import Config
    from gimle.hugin.agent.task import Task
    from gimle.hugin.interaction.task_result import TaskResult
    from gimle.hugin.llm import completion
    from gimle.hugin.llm.models.openai import OpenAIModel
    from gimle.hugin.tools.tool import Tool, ToolConfig, ToolResponse

    from .fake_provider import MARKER, MODEL, TOOL_SCHEMA, evidence

    def forbidden(*args, **kwargs):
        raise AssertionError(
            "ambient discovery, credentials or outcome reporting"
        )

    monkeypatch.setattr(completion, "get_model_registry", forbidden)
    monkeypatch.setattr(completion, "ensure_credentials_loaded", forbidden)
    monkeypatch.setattr("gimle.hugin.agent.session.report_outcome", forbidden)
    calls = []

    def execute(stack, proof_ref, options):
        calls.append(proof_ref)
        error, result = evidence(proof_ref, options)
        return ToolResponse(is_error=error, content=result)

    tool = Tool(
        "fixture_evidence",
        "Synthetic evidence only",
        {},
        False,
        ToolConfig(),
        func=execute,
        input_schema=TOOL_SCHEMA,
    )
    Tool.registry.register(tool, replace=False)
    try:
        with openai.OpenAI(
            base_url=fake_provider.base_url,
            api_key="fixture-only-not-a-provider-key",  # pragma: allowlist secret - local fake only
            max_retries=0,
            http_client=openai.DefaultHttpxClient(trust_env=False),
        ) as client:
            model = OpenAIModel(
                MODEL, client=client, tool_choice="auto", max_tokens=128
            )

            def transport(**kwargs):
                assert kwargs.pop("llm_model") == MODEL
                return model.chat_completion(**kwargs).to_dict()

            with Session(hugin_environment, completion=transport) as session:
                agent = session.create_agent_from_task(
                    Config(
                        name="native-fixture",
                        description="Fixture",
                        system_template="Use fixture_evidence, recover from errors, then finish.",
                        llm_model=MODEL,
                        tools=[tool.name],
                        enable_builtin_agents=False,
                    ),
                    Task(
                        name="fixture",
                        description="Fixture",
                        prompt="Fetch fixture evidence.",
                    ),
                )
                session.run(max_llm_calls=3, max_iterations=30)
                assert session.llm_calls == 3
                results = [
                    i
                    for i in agent.stack.interactions
                    if isinstance(i, TaskResult)
                ]
                assert results[-1].result == MARKER
        assert calls == ["fixture-missing", "fixture-a"]
        assert len(fake_provider.requests) == 3
        assert not fake_provider.errors
        import hashlib
        import json

        (tmp_path / "hugin-result.json").write_text(
            json.dumps(
                {
                    "model_requests": len(fake_provider.requests),
                    "tool_calls": calls,
                    "final_result": MARKER,
                    "ambient_loaders_refused": True,
                    "request_sha256": [
                        hashlib.sha256(
                            json.dumps(r, sort_keys=True).encode()
                        ).hexdigest()
                        for r in fake_provider.requests
                    ],
                },
                indent=2,
            )
        )
    finally:
        Tool.registry.unregister(tool.name, tool)


def test_missing_usage_remains_unknown():
    """Transport must not turn a missing provider usage report into zero spend."""
    from types import SimpleNamespace

    from gimle.hugin.llm.models.openai import OpenAIModel

    response = SimpleNamespace(
        id="fixture-response",
        usage=None,
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content="done", tool_calls=[])
            )
        ],
    )
    client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(create=lambda **kwargs: response)
        )
    )
    result = OpenAIModel("fixture", client=client).chat_completion(
        "sys", [], []
    )
    assert result.input_tokens is None
    assert result.output_tokens is None


def test_close_revokes_managed_completion(hugin_environment):
    """A closed managed session cannot silently return to ambient transport."""
    session = Session(hugin_environment, completion=lambda **kwargs: {})
    session.close()
    with pytest.raises(RuntimeError, match="requires explicit rebinding"):
        session.complete("system", [], [], "fixture")
