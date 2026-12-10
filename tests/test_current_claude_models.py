"""Tests for the current Claude models behind the ``latest`` aliases.

Claude Sonnet 4.5 is retired and Claude Opus 4.5 retires on 2027-01-22. Their
successors, Sonnet 5.5 and Opus 5.5, reject a non-default ``temperature`` and a
forced ``tool_choice`` (``any`` or ``tool``) with HTTP 400. These tests pin the
request shape for those models and the adapter behavior that replaces forced
tool use: a reply without a tool call is retried with a reminder to call one.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

AUTO_TOOL_CHOICE = {"type": "auto", "disable_parallel_tool_use": True}


def _tool_use(name, input, id):
    """Build an Anthropic-style tool_use content block."""
    return SimpleNamespace(type="tool_use", name=name, input=input, id=id)


def _text(text):
    """Build an Anthropic-style text content block."""
    return SimpleNamespace(type="text", text=text)


def _thinking():
    """Build an Anthropic-style thinking block with omitted display text."""
    return SimpleNamespace(type="thinking", thinking="", signature="sig")


def _response(*content, stop_reason=None, category=None):
    """Build a fake Messages API response with the given content blocks."""
    if stop_reason is None:
        has_tool = any(block.type == "tool_use" for block in content)
        stop_reason = "tool_use" if has_tool else "end_turn"
    return SimpleNamespace(
        content=list(content),
        stop_reason=stop_reason,
        stop_details=SimpleNamespace(category=category) if category else None,
        usage=SimpleNamespace(input_tokens=1, output_tokens=1),
        id="r",
    )


def _tool():
    """Build a minimal tool definition."""
    return SimpleNamespace(
        name="read_file",
        description="d",
        parameters={"path": {"type": "string", "description": "p"}},
    )


def _run(model, responses, tools=None, messages=None):
    """Run one chat completion against scripted responses.

    Returns:
        The model response and the mock ``messages.create``.
    """
    create = MagicMock(side_effect=list(responses))
    fake_client = MagicMock()
    fake_client.with_options.return_value.messages.create = create
    if messages is None:
        messages = [{"role": "user", "content": "hi"}]
    with patch("anthropic.Anthropic", return_value=fake_client):
        result = model.chat_completion(
            "sys", messages, [_tool()] if tools is None else tools
        )
    return result, create


class TestLatestAliases:
    """The ``latest`` aliases point at models Anthropic still serves."""

    @pytest.mark.parametrize(
        "alias, model_name",
        [
            ("sonnet-latest", "claude-sonnet-5-5"),
            ("claude-sonnet-5-5", "claude-sonnet-5-5"),
            ("opus-latest", "claude-opus-5-5"),
            ("claude-opus-5-5", "claude-opus-5-5"),
        ],
    )
    def test_alias_resolves_to_current_model(self, alias, model_name):
        """Each alias resolves to the current Sonnet or Opus model."""
        from gimle.hugin.llm.models.model_registry import get_model_registry

        registry = get_model_registry()
        assert registry.get_model(alias).model_name == model_name
        assert registry.get_provider(alias) == "anthropic"

    @pytest.mark.parametrize(
        "alias",
        [
            "sonnet-latest",
            "claude-sonnet-5-5",
            "opus-latest",
            "claude-opus-5-5",
        ],
    )
    def test_request_omits_temperature_and_forced_tool_use(self, alias):
        """Requests carry no temperature and let the model choose its tool."""
        from gimle.hugin.llm.models.model_registry import get_model_registry

        model = get_model_registry().get_model(alias)
        _, create = _run(model, [_response(_tool_use("read_file", {}, "t1"))])

        kwargs = create.call_args.kwargs
        assert "temperature" not in kwargs
        assert kwargs["tool_choice"] == AUTO_TOOL_CHOICE
        assert kwargs["max_tokens"] == 16000

    def test_default_tool_choice_is_not_shared(self):
        """Each model owns its tool choice, so changing one leaves others."""
        from gimle.hugin.llm.models.anthropic import AnthropicModel

        first = AnthropicModel(model_name="claude-test")
        second = AnthropicModel(model_name="claude-test")
        first.tool_choice["type"] = "auto"

        assert second.tool_choice["type"] == "any"


class TestToolCallRetry:
    """A model on ``auto`` that answers in text is asked again to call a tool."""

    def _auto_model(self, **kwargs):
        from gimle.hugin.llm.models.anthropic import AnthropicModel

        return AnthropicModel(
            model_name="claude-test",
            temperature=None,
            tool_choice=AUTO_TOOL_CHOICE,
            **kwargs,
        )

    def test_text_reply_is_retried_until_a_tool_is_called(self):
        """The second attempt's tool call is returned."""
        messages = [{"role": "user", "content": "hi"}]
        result, create = _run(
            self._auto_model(),
            [
                _response(_text("I will read the file now.")),
                _response(_tool_use("read_file", {"path": "a"}, "t1")),
            ],
            messages=messages,
        )

        assert result.tool_call == "read_file"
        assert result.content == {"path": "a"}
        assert create.call_count == 2

        retry_messages = create.call_args_list[1].kwargs["messages"]
        assert retry_messages[:-1] == [{"role": "user", "content": "hi"}]
        reminder = retry_messages[-1]
        assert reminder["role"] == "user"
        assert "read_file" in reminder["content"]
        assert messages == [{"role": "user", "content": "hi"}]

    def test_usage_counts_every_attempt(self):
        """Token usage includes the attempts that produced no tool call."""
        result, _ = _run(
            self._auto_model(),
            [
                _response(_text("thinking out loud")),
                _response(_tool_use("read_file", {}, "t1")),
            ],
        )

        assert result.input_tokens == 2
        assert result.output_tokens == 2

    def test_text_is_returned_after_the_retries_run_out(self):
        """When the model never calls a tool, its last text is the answer."""
        result, create = _run(
            self._auto_model(tool_call_retries=2),
            [
                _response(_text("one")),
                _response(_text("two")),
                _response(_text("three")),
            ],
        )

        assert result.tool_call is None
        assert result.content == "three"
        assert create.call_count == 3

    def test_reminder_follows_a_tool_result_turn(self):
        """The reminder is appended after the tool result, which is kept."""
        history = [
            {"role": "user", "content": "start"},
            {
                "role": "assistant",
                "content": [
                    {
                        "type": "tool_use",
                        "id": "t0",
                        "name": "read_file",
                        "input": {},
                    }
                ],
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "t0",
                        "name": "read_file",
                        "content": "file text",
                    }
                ],
            },
        ]
        _, create = _run(
            self._auto_model(),
            [
                _response(_text("Here is what I found.")),
                _response(_tool_use("read_file", {}, "t1")),
            ],
            messages=history,
        )

        retry_messages = create.call_args_list[1].kwargs["messages"]
        assert retry_messages[:-1] == history
        assert "name" not in history[2]["content"][0]
        assert retry_messages[-1]["role"] == "user"

    def test_no_retries_configured_means_one_request(self):
        """``tool_call_retries=0`` sends a single request."""
        result, create = _run(
            self._auto_model(tool_call_retries=0),
            [_response(_text("text"))],
        )

        assert result.content == "text"
        assert create.call_count == 1

    def test_forced_tool_choice_is_not_retried(self):
        """Models on forced tool use keep the single-request behavior."""
        from gimle.hugin.llm.models.anthropic import AnthropicModel

        result, create = _run(
            AnthropicModel(model_name="claude-test"),
            [_response(_text("done"))],
        )

        assert result.content == "done"
        assert create.call_count == 1

    def test_requests_without_tools_are_not_retried(self):
        """A plain text request has no tool to remind the model about."""
        result, create = _run(
            self._auto_model(), [_response(_text("hello"))], tools=[]
        )

        assert result.content == "hello"
        assert create.call_count == 1


class TestThinkingBlocks:
    """Thinking blocks never hide the text or tool call that follows them."""

    def test_text_after_a_thinking_block_is_returned(self):
        """The reply text is read from the text block, not the first block."""
        from gimle.hugin.llm.models.anthropic import AnthropicModel

        result, _ = _run(
            AnthropicModel(model_name="claude-test", temperature=None),
            [_response(_thinking(), _text("line one\nline two"))],
            tools=[],
        )

        assert result.content == "line one\nline two"

    def test_tool_call_after_a_thinking_block_is_returned(self):
        """A thinking block before the tool call does not hide the call."""
        from gimle.hugin.llm.models.anthropic import AnthropicModel

        result, _ = _run(
            AnthropicModel(model_name="claude-test", temperature=None),
            [_response(_thinking(), _tool_use("read_file", {}, "t1"))],
        )

        assert result.tool_call == "read_file"
        assert result.extra_content == []


class TestIncompleteResponses:
    """Refusals, truncations and empty replies fail instead of succeeding.

    A reply without a tool call ends the agent's task as a success, so these
    must not be returned as text.
    """

    def _auto_model(self):
        from gimle.hugin.llm.models.anthropic import AnthropicModel

        return AnthropicModel(
            model_name="claude-test",
            temperature=None,
            tool_choice=AUTO_TOOL_CHOICE,
        )

    def test_refusal_raises_without_retrying(self):
        """A refusal is reported with its category and sent only once."""
        from gimle.hugin.llm.models.anthropic import IncompleteResponseError

        with pytest.raises(IncompleteResponseError, match="refusal.*cyber"):
            _run(
                self._auto_model(),
                [_response(stop_reason="refusal", category="cyber")],
            )

    def test_max_tokens_without_a_tool_call_raises_without_retrying(self):
        """Thinking that used up the token limit is not retried as is."""
        from gimle.hugin.llm.models.anthropic import IncompleteResponseError

        create_calls = []

        def record(*args, **kwargs):
            create_calls.append(kwargs)
            return _response(_thinking(), stop_reason="max_tokens")

        fake_client = MagicMock()
        fake_client.with_options.return_value.messages.create = record
        with patch("anthropic.Anthropic", return_value=fake_client):
            with pytest.raises(IncompleteResponseError, match="max_tokens"):
                self._auto_model().chat_completion(
                    "sys", [{"role": "user", "content": "hi"}], [_tool()]
                )
        assert len(create_calls) == 1

    def test_thinking_only_reply_raises_after_retries(self):
        """A reply with no text and no tool call is never returned."""
        from gimle.hugin.llm.models.anthropic import IncompleteResponseError

        with pytest.raises(IncompleteResponseError, match="end_turn"):
            _run(self._auto_model(), [_response(_thinking())] * 3)

    def test_text_blocks_are_joined_with_newlines(self):
        """Separate text blocks keep a line break between them."""
        result, _ = _run(
            self._auto_model(),
            [_response(_text("first"), _thinking(), _text("second"))],
            tools=[],
        )

        assert result.content == "first\nsecond"
