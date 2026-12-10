"""Anthropic model implementation module."""

import copy
import logging
from typing import Any, Dict, List, Optional

import anthropic

from gimle.hugin.llm.router_correlation import router_headers
from gimle.hugin.tools.tool import Tool

from .model import Model, ModelResponse

FORCED_TOOL_CHOICE: Dict[str, Any] = {
    "type": "any",
    "disable_parallel_tool_use": True,
}
"""Require exactly one tool call: the default for models that allow it."""

AUTO_TOOL_CHOICE: Dict[str, Any] = {
    "type": "auto",
    "disable_parallel_tool_use": True,
}
"""Allow at most one tool call, for models that reject forced tool use."""


class IncompleteResponseError(RuntimeError):
    """The model stopped without a tool call or any usable text.

    Raised for a refusal, a reply cut off at ``max_tokens`` (adaptive
    thinking counts toward that limit) or an empty reply. Returning any of
    these as text would end the agent's task as a success.
    """


class AnthropicModel(Model):
    """Anthropic model implementation."""

    def __init__(
        self,
        model_name: str,
        temperature: Optional[float] = 0,
        max_tokens: int = 5000,
        tool_choice: Optional[Dict[str, Any]] = None,
        tool_call_retries: int = 2,
    ):
        """Initialize the Anthropic model.

        A ``temperature`` of None omits the parameter from requests, for models
        that reject it. ``tool_choice`` defaults to forced tool use. Models
        that reject forced tool use take ``AUTO_TOOL_CHOICE`` instead; with it,
        a reply that calls no tool is retried up to ``tool_call_retries``
        times with a reminder to call one.
        """
        super().__init__(
            config={
                "model": model_name,
                "temperature": temperature,
                "max_tokens": max_tokens,
                "tool_choice": dict(
                    FORCED_TOOL_CHOICE if tool_choice is None else tool_choice
                ),
                "tool_call_retries": tool_call_retries,
            }
        )

    def _sampling(self) -> Dict[str, Any]:
        """Return the sampling parameters to send; empty when none are set."""
        if self.temperature is None:
            return {}
        return {"temperature": self.temperature}

    def chat_completion(
        self,
        system_prompt: str,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Tool]] = None,
    ) -> ModelResponse:
        """Generate a chat completion using Anthropic API."""
        if tools is None:
            tools = []
        logging.debug(
            f"Using Anthropic with {self.config=} tools={[t.name for t in tools]}"
        )
        client = anthropic.Anthropic()

        tools_to_use = []
        for tool in tools:
            tools_to_use.append(
                {
                    "name": tool.name,
                    "description": tool.description,
                    "input_schema": (
                        copy.deepcopy(tool.input_schema)
                        if getattr(tool, "input_schema", None) is not None
                        else {
                            "type": "object",
                            "properties": {
                                name: {
                                    "type": params["type"],
                                    "description": params["description"],
                                }
                                for name, params in tool.parameters.items()
                            },
                            "required": [
                                name
                                for name, params in tool.parameters.items()
                                if params.get("required")
                            ],
                        }
                    ),
                }
            )

        for message in messages:
            if isinstance(message["content"], list):
                for part in message["content"]:
                    if part["type"] == "tool_result":
                        part.pop("name", None)

        Model.log_messages(messages)
        retries = self._tool_call_retries() if tools_to_use else 0
        input_tokens = 0
        output_tokens = 0
        request_messages = messages
        for attempt in range(retries + 1):
            response = self._create(
                client, system_prompt, request_messages, tools, tools_to_use
            )
            input_tokens += response.usage.input_tokens
            output_tokens += response.usage.output_tokens
            if (
                attempt == retries
                or _stop_reason(response) != "end_turn"
                or any(
                    content.type == "tool_use" for content in response.content
                )
            ):
                break
            logging.warning(
                "%s answered without a tool call; asking again (%d/%d)",
                self.model_name,
                attempt + 1,
                retries,
            )
            request_messages = messages + [_tool_reminder(tools)]
        return self._to_model_response(response, input_tokens, output_tokens)

    def _tool_call_retries(self) -> int:
        """Return how often to re-ask for a tool call; 0 under forced use."""
        if self.tool_choice.get("type") != "auto":
            return 0
        return int(self.config.get("tool_call_retries", 0))

    def _create(
        self,
        client: anthropic.Anthropic,
        system_prompt: str,
        messages: List[Dict[str, Any]],
        tools: List[Tool],
        tools_to_use: List[Dict[str, Any]],
    ) -> Any:
        """Send one Messages API request, logging the context on failure."""
        try:
            if tools_to_use:
                response = client.with_options(max_retries=5).messages.create(
                    messages=messages,  # type: ignore[arg-type]
                    **self._sampling(),
                    max_tokens=self.max_tokens,
                    model=self.model_name,
                    system=system_prompt,
                    tools=tools_to_use,  # type: ignore[arg-type]
                    tool_choice=self.tool_choice,
                    extra_headers=router_headers(),
                )
            else:
                response = client.with_options(max_retries=5).messages.create(
                    messages=messages,  # type: ignore[arg-type]
                    **self._sampling(),
                    max_tokens=self.max_tokens,
                    model=self.model_name,
                    system=system_prompt,
                    extra_headers=router_headers(),
                )
        except anthropic.APIError as error:
            logging.error(
                f"""Anthropic Error: {error}\n
MESSAGES:\n{"\n".join([f"{m['role'].upper()}: {m['content']}" for m in messages])}
TOOLS:\n{"\n".join([f"{t.name}: {t.description}" for t in tools])}
TOOL CHOICE:\n{self.tool_choice}
SYSTEM PROMPT:\n{system_prompt}
MODEL:\n{self.model_name}
TEMPERATURE:\n{self.temperature}
MAX TOKENS:\n{self.max_tokens}"""
            )
            raise error
        logging.debug(f"Received response {response.content}")
        logging.debug(
            f"Token usage input={response.usage.input_tokens} "
            f"output={response.usage.output_tokens} for {response.id=}"
        )
        return response

    def _to_model_response(
        self, response: Any, input_tokens: int, output_tokens: int
    ) -> ModelResponse:
        """Convert a Messages API response into a single-tool ModelResponse."""
        # The framework is single-tool-call by construction (ModelResponse
        # carries one tool call), and the request sets
        # disable_parallel_tool_use, so the provider returns at most one
        # tool_use block. Keep the first deterministically; if a second ever
        # arrives, warn rather than silently dropping it — a dropped call the
        # model believes ran is a silent-data-loss bug.
        tool_use_content = None
        extra_content = []
        dropped_tool_uses = []
        for content in response.content:
            if content.type == "tool_use":
                if tool_use_content is None:
                    tool_use_content = content
                else:
                    dropped_tool_uses.append(content.name)
            elif content.type == "text":
                extra_content.append(content.text)

        if dropped_tool_uses and tool_use_content is not None:
            logging.warning(
                "Anthropic returned %d tool calls despite "
                "disable_parallel_tool_use; kept '%s', dropped %s",
                len(dropped_tool_uses) + 1,
                tool_use_content.name,
                dropped_tool_uses,
            )

        if tool_use_content:
            return ModelResponse(
                role="assistant",
                content=tool_use_content.input,
                tool_call=tool_use_content.name,
                tool_call_id=tool_use_content.id,
                extra_content=extra_content,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
            )
        text = "\n".join(extra_content)
        stop_reason = _stop_reason(response)
        if stop_reason in ("refusal", "max_tokens") or not text:
            details = getattr(response, "stop_details", None)
            category = getattr(details, "category", None)
            raise IncompleteResponseError(
                f"{self.model_name} stopped without a tool call or text "
                f"(stop_reason={stop_reason}"
                + (f", category={category}" if category else "")
                + ")"
            )
        return ModelResponse(
            role="assistant",
            content=text,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )


def _stop_reason(response: Any) -> str:
    """Return why the model stopped, treating a missing value as end_turn."""
    return getattr(response, "stop_reason", None) or "end_turn"


def _tool_reminder(tools: List[Tool]) -> Dict[str, Any]:
    """Build the user turn that asks a model on ``auto`` to call a tool.

    It is appended after the existing history, so earlier turns stay byte
    identical; the API merges it with the preceding user turn.
    """
    names = ", ".join(tool.name for tool in tools)
    return {
        "role": "user",
        "content": (
            "Respond by calling exactly one of the available tools "
            f"({names}), not with text."
        ),
    }
