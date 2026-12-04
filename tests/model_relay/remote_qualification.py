"""Inert Task004 qualification preparation over the existing Task048 SSH contract."""

from __future__ import annotations

from taskvalet.ssh_pool import SSHBinding
from taskvalet.swarm_host.mixed_qualification import CASES


def verify_binding(expected: dict, observed: dict) -> None:
    """Reject host, runner or mapping drift before any recovery or dispatch action."""
    pinned = SSHBinding.model_validate(expected)
    actual = SSHBinding.model_validate(observed)
    if pinned != actual:
        raise ValueError(
            "Preserve the original SSH host, runner and mapping binding"
        )


def prepare_remote(evidence: dict[str, str]) -> dict:
    """Record component pins without inventing an installed mixed-agent profile."""
    if any(
        len(pin) != 64 or set(pin) - set("0123456789abcdef")
        for pin in evidence.values()
    ):
        raise ValueError("Use exact component evidence SHA256 pins")
    return {
        "format": "task004.remote-qualification-preparation/v1",
        "hosting_contract": "ssh-hetzner",
        "transport_contract": "taskvalet.ssh_pool.SSHConfig/SSHBinding",
        "lifecycle_contract": "Task048 original runner/session/execution/profile journals and cleanup",
        "approved_ssh_binding": None,
        "component_evidence": dict(evidence),
        "cases": [
            {"id": key, "requirement": text, "status": "not_qualified"}
            for key, text in CASES
        ],
        "blockers": [
            "Approve the exact installed host/runner/configuration and boot/session incarnation",
            "Add and qualify the mixed-agent runtime/profile through the existing Task048 lifecycle; a prepared Lean-worker profile is insufficient",
            "Run the full installed mixed-runtime and real-job cancellation/exit matrix through that admitted remote profile",
            "Qualify reboot/power-loss and unknown-lease recovery without second-host fallback or deadline resets",
        ],
        "operator_steps": [
            "Verify pinned runtime/root/provider/skill/preset artifacts without starting services",
            "Inspect the already prepared SSH host mapping and approve its exact binding",
            "Admit one execution only after all profile and original-lifetime gates pass",
            "Use original execution/session/claim journals for status, cancellation, recovery and artifact retrieval",
        ],
        "qualification_ready": False,
        "model_spend_micro_usd": 0,
        "deployments_performed": 0,
        "cloud_allocations_performed": 0,
        "launch_allowed": False,
        "production_qualified": False,
    }
