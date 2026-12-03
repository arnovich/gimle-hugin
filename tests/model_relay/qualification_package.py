"""Compile an inert candidate through Taskvalet's private preparation contract.

This fixture does not install a runtime or implement a dispatcher. Missing Linux
artifacts remain missing; the existing tested workflow is not called qualified.
"""

from __future__ import annotations

import base64
import hashlib
import inspect
import json
import os
import stat
from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import Path
from types import SimpleNamespace

from taskvalet.swarm_host.linux import LinuxHost
from taskvalet.swarm_host.mixed_qualification import (
    ARTIFACT_ROLES,
    SUPPORTING_ROLES,
    MixedHostCandidate,
    inspect_bundle,
)

from gimle.hugin.integrations.unix_transport import UnixRelayClient

from .coordination import CoordinationTrial


def resource_bundle(source: Traversable) -> bytes:
    """Preserve every installed resource byte, including referenced sibling skills."""
    entries = {}

    def collect(node: Traversable, prefix: str = "") -> None:
        """Use stable relative names without reserializing original resource data."""
        for child in sorted(node.iterdir(), key=lambda item: item.name):
            name = prefix + child.name
            if child.is_dir():
                collect(child, name + "/")
            elif child.is_file():
                entries[name] = base64.b64encode(child.read_bytes()).decode(
                    "ascii"
                )

    collect(source)
    return json.dumps(
        {"format": "fixture.byte-bundle/v1", "files": entries}, sort_keys=True
    ).encode()


def prepare_candidate(
    trial: CoordinationTrial,
    budget: SimpleNamespace,
    root: Path,
    inputs: dict[str, Path],
) -> tuple[MixedHostCandidate, dict]:
    """Copy explicit inert inputs once; retain the complete original RunSpec."""
    if set(inputs) - {
        "hugin_wheel",
        "taskvalet_wheel",
        "glitnir_core_wheel",
        "glitnir_worker_wheel",
    }:
        raise ValueError(
            "Only explicit wheel inputs are supported by this fixture"
        )
    if budget.spec != budget.ledger.specification() or set(trial.roles) != {
        m.name for m in budget.spec.members
    }:
        raise ValueError(
            "Candidate must retain the exact tested ledger specification"
        )
    for member in budget.spec.members:
        if (
            member.binding != trial.bindings[member.name]
            or (member.runtime, member.preset) != trial.roles[member.name]
            or member.compute_binding
            != trial.participants[member.name].compute_binding
        ):
            raise ValueError(
                "Candidate bindings differ from the original tested members"
            )
    root.mkdir(mode=0o700)
    pins = []

    def pin_bytes(role: str, wire: bytes) -> None:
        """Write private artifact bytes without changing a previous candidate."""
        if role not in {*ARTIFACT_ROLES, *SUPPORTING_ROLES}:
            raise ValueError("Unknown candidate artifact role")
        path = root / (role + ".artifact")
        with path.open("xb") as stream:
            stream.write(wire)
        path.chmod(0o600)
        pins.append(
            {
                "role": role,
                "path": path.name,
                "sha256": hashlib.sha256(wire).hexdigest(),
                "size": len(wire),
                "platform": "any",
            }
        )

    for role, source in sorted(inputs.items()):
        descriptor = os.open(
            source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        )
        try:
            observed = os.fstat(descriptor)
            if (
                not stat.S_ISREG(observed.st_mode)
                or not 0 < observed.st_size <= 1024**3
            ):
                raise ValueError("Wheel input must be a bounded regular file")
            path = root / (role + ".artifact")
            digest, count = hashlib.sha256(), 0
            with path.open("xb") as stream:
                while chunk := os.read(
                    descriptor, min(65536, observed.st_size + 1 - count)
                ):
                    count += len(chunk)
                    if count > observed.st_size:
                        raise ValueError("Wheel input grew during preparation")
                    stream.write(chunk)
                    digest.update(chunk)
            path.chmod(0o600)
            if count != observed.st_size:
                raise ValueError("Wheel input shrank during preparation")
            pins.append(
                {
                    "role": role,
                    "path": path.name,
                    "sha256": digest.hexdigest(),
                    "size": count,
                    "platform": "any",
                }
            )
        finally:
            os.close(descriptor)
    pin_bytes(
        "unix_client_source",
        Path(inspect.getfile(UnixRelayClient)).read_bytes(),
    )
    pin_bytes(
        "coding_skill",
        resource_bundle(files("taskvalet").joinpath("skills")),
    )
    pin_bytes(
        "preset_bundle",
        resource_bundle(files("taskvalet").joinpath("presets")),
    )
    policy = LinuxHost.member_properties(
        Path("/var/lib/taskvalet-swarm-host/private"),
        Path("/var/lib/taskvalet-swarm-host/private/member.json"),
        Path("/run/taskvalet-model-relay"),
    )
    pin_bytes(
        "policy_template",
        json.dumps(
            {
                "scope": "Existing LinuxHost policy template; not mixed-runtime qualification",
                "properties": policy,
            },
            sort_keys=True,
        ).encode(),
    )
    candidate = MixedHostCandidate.model_validate_json(
        json.dumps(
            {
                "format": "taskvalet.mixed-host-candidate/v1",
                "target_platform": "linux/amd64",
                "hosting_contract": "ssh-hetzner",
                "teams": [
                    {
                        "name": "a",
                        "producer": "a_hugin",
                        "collaborator": "a_coding",
                    },
                    {
                        "name": "b",
                        "producer": "b_coding",
                        "collaborator": "b_hugin",
                    },
                ],
                "reviewer": "reviewer",
                "spec": budget.spec.model_dump(mode="json"),
                "artifacts": pins,
            }
        )
    )
    report = inspect_bundle(candidate, root)
    for name, value in (
        ("candidate.json", candidate.model_dump(mode="json")),
        ("inspection.json", report),
    ):
        path = root / name
        path.write_text(json.dumps(value, indent=2) + "\n")
        path.chmod(0o600)
    return candidate, report
