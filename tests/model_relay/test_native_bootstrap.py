"""The actual service entry component uses the public codec and guarded broker.

This trusted-host component test does not qualify systemd, a guardian or native
worker isolation. All model replies and compute results are deterministic.
"""

import secrets
from uuid import uuid4

import pytest

taskvalet = pytest.importorskip("taskvalet")


@pytest.mark.parametrize("runtime_entry", ["fixture", "reusable", "coding"])
def test_bootstrap_runs_native_hugin_over_private_model_and_tool_channels(
    managed_trial,
    tmp_path,
    native_service_host,
    runtime_entry,
    native_runtime_member,
    native_request_capture,
):
    """Four actual SDK/model turns retain host accounting and original authorship."""
    import os
    import sys

    from taskvalet.swarm_host.broker import MemberBroker
    from taskvalet.swarm_host.ipc import Endpoint
    from taskvalet.swarm_host.native_bootstrap import ServiceConfig
    from taskvalet.swarm_host.native_tools import HTTPTools

    from .coordination_native import CoordinationProvider, run_hugin
    from .metered_gateway import MeteredGateway
    from .unix_relay import UnixRelay

    if runtime_entry == "coding" and (
        sys.platform != "darwin"
        or os.environ.get("TASK004_NATIVE_TRANSPORT") != "1"
    ):
        pytest.skip("Explicit installed native coding fixture opt-in required")
    trial, budget = managed_trial.trial, managed_trial.budget
    managed_trial.admit()
    role = "b_coding" if runtime_entry == "coding" else "a_hugin"
    with CoordinationProvider(trial, role) as upstream:
        native_request_capture(upstream)
        core = MeteredGateway(budget, upstream)
        with UnixRelay(core) as relay:
            # This callback is a deterministic component witness, deliberately
            # not evidence of an independent guardian or Linux qualification.
            scope = {
                "relay_run": relay.run,
                "relay_incarnation": relay.incarnation,
                "guardian_incarnation": str(uuid4()),
            }
            broker = MemberBroker(
                budget.ledger,
                budget.tokens,
                clock=budget.clock,
                native_readiness=lambda: dict(scope),
            )
            for name in trial.roles:
                broker.attach(
                    name, trial.participants[name], trial.fixture.binding
                )
            path = relay.path.with_name("tools.sock")

            def dispatch(envelope):
                if envelope["action"] == "native_ready":
                    return broker.dispatch(**envelope)
                return managed_trial.tool_message(envelope)

            with Endpoint(path, dispatch):
                pin = broker.dispatch(
                    role, budget.tokens[role], "native_ready", "", {}
                )
                config = ServiceConfig(
                    pin,
                    str(relay.path),
                    str(path),
                    budget.tokens[role],
                    budget.tokens[role],
                    secrets.token_urlsafe(32),
                    secrets.token_urlsafe(32),
                )
                with native_service_host(config) as frontend:
                    if runtime_entry == "fixture":
                        result = run_hugin(
                            trial,
                            role,
                            frontend.endpoint(),
                            config.model_token,
                            tmp_path / "hugin-service",
                            tools=HTTPTools(
                                frontend.tools_url, config.tool_token
                            ),
                        )
                    else:
                        from pathlib import Path

                        from taskvalet.swarm_host.native_runtime import (
                            RuntimeConfig,
                        )

                        workspace = tmp_path / "reusable-member"
                        workspace.mkdir(mode=0o700)
                        from .check_cli_configuration import BINARY, PIN

                        member = next(
                            m for m in budget.spec.members if m.name == role
                        )
                        runtime = RuntimeConfig(
                            member=member,
                            spec_sha256=budget.spec.digest,
                            deadline=budget.ledger.snapshot()[
                                "work_monotonic_deadline"
                            ],
                            model_url=frontend.endpoint().base_url,
                            tool_url=frontend.tools_url,
                            model_token=config.model_token,
                            tool_token=config.tool_token,
                            site_packages=str(
                                Path(taskvalet.__file__).parent.parent
                            ),
                            **(
                                {
                                    "coding_binary": str(BINARY),
                                    "coding_sha256": PIN,
                                }
                                if runtime_entry == "coding"
                                else {}
                            ),
                        )
                        result = native_runtime_member(
                            runtime,
                            workspace,
                            frontend.endpoint().server.server_port,
                        )
                        assert result["review_observed"]
                        assert len(list(workspace.glob("receipt-*.json"))) == 4
                        assert not (workspace / "pending-tool.json").exists()
                    if runtime_entry != "coding":
                        assert result["calls"] == 4
                    relay.wait_for_acks(4)
                assert not upstream.errors
    status = budget.ledger.snapshot()
    # Codex may finish its terminal summary before the supervisor observes Review.
    # Count that real metered turn; no call or budget limit is reset or widened.
    assert status["calls"] in ({4, 5} if runtime_entry == "coding" else {4})
    assert status["exposure_micro_usd"] == 5 * status["calls"]
    assert status["unsettled_calls"] == 0
    assert (
        trial.fixture.service.detail(trial.fixture.project, trial.tasks[role])[
            "stage"
        ]
        == "review"
    )


def test_coding_tool_helper_keeps_committed_receipt_after_lost_reply(
    managed_trial, tmp_path
):
    """A restarted MCP helper cannot issue another job after an unknown response."""
    import json
    import subprocess
    import sys

    from taskvalet.swarm_host.inventory import Inventory
    from taskvalet.swarm_host.ipc import Endpoint
    from taskvalet.swarm_host.native_frontend import (
        FrontendConfig,
        NativeFrontend,
    )
    from taskvalet.swarm_host.native_tools import BrokerChannel

    from .coordination_native import CoordinationProvider, write_mcp_helper
    from .metered_gateway import MeteredGateway
    from .unix_relay import UnixRelay

    managed_trial.admit()
    trial, budget = managed_trial.trial, managed_trial.budget
    role = "a_hugin"

    class LostReply(BrokerChannel):
        def dispatch(self, action, identity, body, *, timeout):
            value = super().dispatch(action, identity, body, timeout=timeout)
            if action == "invoke":
                raise OSError("synthetic loss after native commit")
            return value

    with CoordinationProvider(trial, role) as upstream:
        with UnixRelay(MeteredGateway(budget, upstream)) as relay:
            path = relay.path.with_name("tools.sock")
            with Endpoint(path, managed_trial.tool_message):
                with NativeFrontend(
                    None,
                    FrontendConfig(
                        role, "hugin", "synthetic-only", 1000000, 128
                    ),
                    tools=LostReply(path, role, budget.tokens[role]),
                ) as frontend:
                    helper, journal = write_mcp_helper(
                        tmp_path,
                        {
                            "url": frontend.tools_url + "/invoke",
                            "token": frontend.tool_token,
                            "definitions": trial.members[role].definitions(),
                        },
                    )
                    call = (
                        json.dumps(
                            {
                                "jsonrpc": "2.0",
                                "id": 4,
                                "method": "tools/call",
                                "params": {
                                    "name": "taskvalet_compute_submit",
                                    "arguments": {
                                        "task": trial.tasks[role],
                                        "source": trial.sources[role],
                                    },
                                },
                            }
                        )
                        + "\n"
                    )
                    command = [
                        sys.executable,
                        str(helper),
                        str(journal),
                        str(tmp_path / "tool-service.json"),
                    ]
                    result = subprocess.run(
                        command,
                        input=call,
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                    assert result.returncode != 0
                    pending = json.loads(
                        journal.with_name(
                            journal.name + ".pending.json"
                        ).read_text()
                    )
                    jobs = Inventory(budget.ledger).resources("job")
                    assert (
                        len(jobs) == 1
                        and jobs[0]["detail"]["tool_request_id"]
                        == pending["request_id"]
                    )
                    restarted = subprocess.run(
                        command,
                        input=call,
                        capture_output=True,
                        text=True,
                        timeout=10,
                    )
                    assert (
                        restarted.returncode != 0
                        and "reconciliation_required" in restarted.stderr
                    )
                    assert Inventory(budget.ledger).resources("job") == jobs
