"""Native Hugin child for the offline shared-relay fixture only."""

import argparse
import json
import os
from pathlib import Path
from urllib.parse import urlparse


def run(base_url: str, workspace: Path) -> dict:
    """Use actual Session/SDK/tools; forbid ambient model/credential discovery."""
    import openai

    from gimle.hugin.agent.config import Config
    from gimle.hugin.agent.environment import Environment
    from gimle.hugin.agent.session import Session
    from gimle.hugin.agent.task import Task
    from gimle.hugin.interaction.task_result import TaskResult
    from gimle.hugin.llm import completion
    from gimle.hugin.llm.models.openai import OpenAIModel
    from gimle.hugin.storage.local import LocalStorage
    from gimle.hugin.tools.tool import Tool, ToolConfig, ToolResponse

    from .fake_provider import MARKER, TOOL_SCHEMA, evidence

    parsed = urlparse(base_url)
    if (
        parsed.scheme != "http"
        or parsed.hostname != "127.0.0.1"
        or parsed.path != "/members/hugin/v1"
    ):
        raise ValueError("Only the private fixture relay is allowed")

    def forbidden(*args, **kwargs):
        raise RuntimeError("Ambient credentials/model discovery refused")

    completion.get_model_registry = forbidden
    completion.ensure_credentials_loaded = forbidden
    calls = []

    def execute(stack, proof_ref, options):
        calls.append(proof_ref)
        failed, result = evidence(proof_ref, options)
        return ToolResponse(is_error=failed, content=result)

    tool = Tool(
        "fixture_evidence",
        "Synthetic evidence",
        {},
        False,
        ToolConfig(),
        func=execute,
        input_schema=TOOL_SCHEMA,
    )
    Tool.registry.register(tool, replace=False)
    try:
        with openai.OpenAI(
            base_url=base_url,
            api_key=os.environ["TASK004_FAKE_TOKEN"],
            max_retries=0,
            http_client=openai.DefaultHttpxClient(trust_env=False),
        ) as client:
            model = OpenAIModel(
                "synthetic-only",
                client=client,
                tool_choice="auto",
                max_tokens=128,
            )

            def transport(**kwargs):
                if kwargs.pop("llm_model") != "synthetic-only":
                    raise ValueError("Fixture model changed")
                return model.chat_completion(**kwargs).to_dict()

            env = Environment(storage=LocalStorage(str(workspace / "storage")))
            with Session(env, completion=transport) as session:
                agent = session.create_agent_from_task(
                    Config(
                        name="budget-fixture",
                        description="Fixture",
                        system_template="Use the synthetic fixture tool.",
                        llm_model="synthetic-only",
                        tools=[tool.name],
                        enable_builtin_agents=False,
                    ),
                    Task(
                        name="fixture",
                        description="Fixture",
                        prompt="Read fixture evidence.",
                    ),
                )
                session.run(max_llm_calls=3, max_iterations=30)
                results = [
                    i
                    for i in agent.stack.interactions
                    if isinstance(i, TaskResult)
                ]
                if (
                    not results
                    or results[-1].result != MARKER
                    or calls != ["fixture-missing", "fixture-a"]
                ):
                    raise RuntimeError("Native Hugin fixture did not complete")
                return {
                    "calls": session.llm_calls,
                    "tools": calls,
                    "result": MARKER,
                }
    finally:
        Tool.registry.unregister(tool.name, tool)


def main() -> None:
    """Write a bounded credential-free native result or failure indication."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--workspace", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = run(args.base_url, args.workspace)
    except Exception as error:
        print(json.dumps({"failed": True, "error_type": type(error).__name__}))
        raise SystemExit(1)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
