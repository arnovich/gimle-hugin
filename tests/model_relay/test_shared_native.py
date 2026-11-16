"""Both actual native engines must pass through one real Taskvalet ledger."""

import importlib
import json
import os
import sys

import pytest

from .codex_fixture import completed_output, run_codex
from .shared_native_fixture import run_hugin

pytest.importorskip("taskvalet")
MeteredGateway = importlib.import_module(
    ".metered_gateway", __package__
).MeteredGateway

pytestmark = pytest.mark.skipif(
    sys.platform != "darwin"
    or os.environ.get("TASK004_NATIVE_TRANSPORT") != "1",
    reason="Explicit native macOS fixture opt-in required",
)


@pytest.mark.parametrize("shared_budget", [40, 20], indirect=True)
def test_native_hugin_and_codex_share_one_cap(
    shared_budget, synthetic_upstream, tmp_path, native_gateway
):
    """Check native hugin and codex share one cap."""
    with native_gateway(shared_budget, synthetic_upstream) as gateway:
        hugin = run_hugin(
            tmp_path / "hugin-workspace",
            gateway.endpoint("hugin"),
            gateway.native_tokens["hugin"],
        )
        assert hugin["exit"] == 0, hugin["stderr"][-4000:]
        assert json.loads(hugin["stdout"])["calls"] == 3
        coding_workspace = tmp_path / "coding-workspace"
        coding_workspace.mkdir(mode=0o700)
        codex = run_codex(
            coding_workspace,
            gateway.endpoint("codex"),
            model="synthetic-only",
            token=gateway.native_tokens["codex"],
        )
        state = shared_budget.ledger.snapshot()
        if shared_budget.spec.budget_micro_usd == 40:
            assert codex["exit"] == 0, (
                codex["stderr"][-2000:],
                codex["stdout"][-3000:],
            )
            assert completed_output(codex["stdout"])
            assert [c["is_error"] for c in codex["mcp_calls"]] == [True, False]
            assert state["calls"] == 6 and state["exposure_micro_usd"] == 30
            assert state["unsettled_calls"] == 0
            assert [
                o["before_dispatch"]["exposure_micro_usd"]
                for o in gateway.observations
            ] == [10, 15, 20, 25, 30, 35]
            assert len(synthetic_upstream.requests) == 6
            if gateway.unix:
                gateway.unix.wait_for_acks(6)
                assert len(gateway.unix.acknowledged) == 6
        else:
            assert codex["exit"] != 0 and not codex["mcp_calls"]
            assert state["state"] == "fenced"
            assert state["calls"] == 3 and state["exposure_micro_usd"] == 15
            assert len(synthetic_upstream.requests) == 3
        (tmp_path / "shared-native-result.json").write_text(
            json.dumps(
                {
                    "hugin": hugin,
                    "codex": codex,
                    "ledger": state,
                    "observations": gateway.observations,
                },
                indent=2,
            )
        )


@pytest.mark.parametrize(
    "synthetic_upstream", ["missing_usage", "truncated_stream"], indirect=True
)
def test_native_unknown_usage_or_stream_fences_both_members(
    shared_budget, synthetic_upstream, tmp_path, native_gateway
):
    """Check native unknown usage or stream fences both members."""
    with native_gateway(shared_budget, synthetic_upstream) as gateway:
        if synthetic_upstream.fault == "missing_usage":
            result = run_hugin(
                tmp_path / "hugin-failure",
                gateway.endpoint("hugin"),
                gateway.native_tokens["hugin"],
            )
        else:
            workspace = tmp_path / "codex-failure"
            workspace.mkdir(mode=0o700)
            result = run_codex(
                workspace,
                gateway.endpoint("codex"),
                model="synthetic-only",
                token=gateway.native_tokens["codex"],
            )
            assert (
                result["mcp_calls"] == []
            )  # No partial tool event escaped buffering.
        assert result["exit"] != 0
        state = shared_budget.host.open(shared_budget.spec.run_id)
        state.recover(clock=shared_budget.clock)
        assert state.snapshot()["unsettled_calls"] == 1
        assert state.snapshot()["exposure_micro_usd"] == 10
        assert state.snapshot()["state"] == "fenced"
        assert len(synthetic_upstream.requests) == 1
