"""Run one explicitly bound Taskvalet agent with native Session budget controls."""

import math
import time
from typing import Any, Callable

from gimle.hugin.agent.config import Config
from gimle.hugin.agent.environment import Environment
from gimle.hugin.agent.session import LLMCallLimitReached, Session
from gimle.hugin.agent.task import Task
from gimle.hugin.integrations.taskvalet import (
    TaskvaletProvider,
    bind_taskvalet_tools,
)
from gimle.hugin.interaction.task_result import TaskResult


class _ReviewTools:
    """Observe scoped Review; all server claims and outcomes remain authoritative."""

    def __init__(self, provider: TaskvaletProvider, task: str) -> None:
        self.provider, self.task = provider, task
        self.completed, self.failed = False, False

    def definitions(self) -> list[dict]:
        """Retain the complete schema and scope provided by the original host."""
        return self.provider.definitions()

    def invoke_result(self, name: str, arguments: dict) -> dict:
        """Stop locally after Review or unknown delivery, without another model call."""
        try:
            result = self.provider.invoke_result(name, arguments)
            if (
                not isinstance(result, dict)
                or type(result.get("is_error")) is not bool
                or not isinstance(result.get("content"), dict)
            ):
                raise ValueError("Native tool result envelope is invalid")
        except BaseException:
            self.failed = True
            raise
        if (
            name == "taskvalet_result"
            and arguments.get("task") == self.task
            and result.get("is_error") is False
        ):
            self.completed = True
        return result


def run_taskvalet_member(
    tools: TaskvaletProvider,
    *,
    environment: Environment,
    completion: Callable[..., dict[str, Any]],
    model: str,
    instructions: str,
    task: str,
    max_llm_calls: int,
    deadline: float,
) -> dict:
    """Run a native agent with explicit transport and the original absolute cutoff.

    Local Review observations never accept a task or advance a host workflow.
    Caller supervision must independently verify Taskvalet state and cleanup.
    """
    if (
        type(max_llm_calls) is not int
        or not 1 <= max_llm_calls <= 10000
        or not math.isfinite(deadline)
        or deadline <= time.monotonic()
        or not callable(completion)
        or not model
        or not instructions
        or not task
    ):
        raise ValueError("Use explicit bounded native member settings")
    provider = _ReviewTools(tools, task)
    with Session(environment, completion=completion) as session:
        agent = session.create_agent_from_task(
            Config(
                name="taskvalet-member",
                description="Bounded Taskvalet member",
                system_template=instructions,
                llm_model=model,
                tools=[],
                enable_builtin_agents=False,
            ),
            Task(
                name="taskvalet-member",
                description="Original assignment",
                prompt=f"Work on the exact assignment {task} through the scoped Taskvalet tools. Request Review when finished.",
            ),
        )
        with bind_taskvalet_tools(agent, provider) as aliases:
            agent.config.tools = aliases
            with session.execution(), session.limit_llm_calls(max_llm_calls):
                try:
                    for _ in range(10000):
                        if time.monotonic() >= deadline:
                            raise TimeoutError(
                                "Original native member deadline expired"
                            )
                        if provider.failed:
                            raise RuntimeError(
                                "Native tool delivery requires host reconciliation"
                            )
                        if provider.completed:
                            # Complete only this framework task; owner acceptance is separate.
                            agent.stack.add_interaction(
                                TaskResult(
                                    stack=agent.stack,
                                    finish_type="success",
                                    result={
                                        "review_observed": True,
                                        "task": task,
                                    },
                                )
                            )
                            session.step()
                            return {
                                "runtime": "hugin",
                                "review_observed": True,
                                "calls": session.llm_calls,
                            }
                        if not session.step() and not provider.completed:
                            break
                        if session.idle_delay:
                            time.sleep(
                                min(
                                    session.idle_delay,
                                    max(0, deadline - time.monotonic()),
                                )
                            )
                except LLMCallLimitReached:
                    pass
        raise RuntimeError("Native member stopped without an observed Review")
