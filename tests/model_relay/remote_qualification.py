"""Inert Task004 qualification preparation over the existing Task048 SSH contract."""

from __future__ import annotations

from pathlib import Path

from taskvalet.ssh_pool import SSHBinding
from taskvalet.swarm_host.manager import HostRuns
from taskvalet.swarm_host.mixed_qualification import CASES
from taskvalet.swarm_host.mixed_ssh_profile import (
    MixedSSHProfile,
    qualification_plan,
    qualification_requirements,
)


def verify_binding(expected: dict, observed: dict) -> None:
    """Reject host, runner or mapping drift before any recovery or dispatch action."""
    pinned = SSHBinding.model_validate(expected)
    actual = SSHBinding.model_validate(observed)
    if pinned != actual:
        raise ValueError(
            "Preserve the original SSH host, runner and mapping binding"
        )


def prepare_remote(
    evidence: dict[str, str],
    *,
    profile: MixedSSHProfile | None = None,
    expected_profile_sha256: str | None = None,
) -> dict:
    """Record component pins without inventing an installed mixed-agent profile."""
    if any(
        len(pin) != 64 or set(pin) - set("0123456789abcdef")
        for pin in evidence.values()
    ):
        raise ValueError("Use exact component evidence SHA256 pins")
    result = {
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
            "Qualify the implemented mixed-agent runtime/profile through the existing Task048 lifecycle; a prepared Lean-worker profile is insufficient",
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
        **qualification_requirements(),
    }

    if profile is not None:
        shared = qualification_plan(profile)
        if shared["profile_sha256"] != expected_profile_sha256:
            raise ValueError(
                "Retain the independently inspected mixed profile pin"
            )
        result.update({k: v for k, v in shared.items() if k != "format"})
    elif expected_profile_sha256 is not None:
        raise ValueError("A profile pin requires its original profile")
    return result


def prepare_bound_remote(
    evidence: dict[str, str],
    profile: MixedSSHProfile,
    expected_profile_sha256: str,
    services: Path,
    bundle: Path,
    host: HostRuns,
    execution: dict,
) -> dict:
    """Use shared fresh byte/lifetime checks without connecting to a remote host."""
    from taskvalet.swarm_host.mixed_ssh_profile import verify_profile

    checked = verify_profile(
        profile, expected_profile_sha256, services, bundle, host, execution
    )
    return prepare_remote(
        evidence,
        profile=checked,
        expected_profile_sha256=expected_profile_sha256,
    )
