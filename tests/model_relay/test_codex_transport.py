"""Run the pinned native CLI against synthetic Responses and stdio MCP."""

import json
import os
import sys

import pytest

from .check_cli_configuration import BINARY
from .codex_fixture import completed_output, run_codex


@pytest.mark.skipif(
    sys.platform != "darwin"
    or not BINARY.exists()
    or os.environ.get("TASK004_NATIVE_TRANSPORT") != "1",
    reason="Explicit TASK004_NATIVE_TRANSPORT=1 and pinned macOS CLI required",
)
def test_native_codex_model_tool_error_and_recovery(tmp_path, fake_provider):
    """The real CLI must send error and success tool feedback back to the model."""
    result = run_codex(tmp_path, fake_provider)
    result["provider_requests"] = fake_provider.requests
    result["provider_errors"] = fake_provider.errors
    (tmp_path / "codex-result.json").write_text(json.dumps(result, indent=2))
    assert result["exit"] == 0, (result["stderr"][-3000:], fake_provider.errors)
    assert completed_output(result["stdout"])
    assert [item["is_error"] for item in result["mcp_calls"]] == [True, False]
    assert len(fake_provider.requests) == 3
    assert not fake_provider.errors


@pytest.mark.skipif(
    sys.platform != "darwin"
    or not BINARY.exists()
    or os.environ.get("TASK004_NATIVE_TRANSPORT") != "1",
    reason="Explicit pinned native macOS fixture opt-in required",
)
def test_required_mcp_failure_prevents_model_dispatch(
    tmp_path, fake_provider, monkeypatch
):
    """Never continue with an unbound model when the required tool bridge fails."""
    from . import codex_fixture

    def broken_helper(directory):
        helper = directory / "broken_mcp.py"
        helper.write_text(
            'raise RuntimeError("synthetic MCP startup failure")\n'
        )
        return helper, directory / "mcp-journal.jsonl"

    monkeypatch.setattr(codex_fixture, "write_mcp_helper", broken_helper)
    result = run_codex(tmp_path, fake_provider)
    assert result["exit"] != 0
    assert fake_provider.requests == []
    assert result["mcp_calls"] == []
