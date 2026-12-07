"""Pinned client-only transport for an original private synthetic archive.

This never owns, starts or replaces the fixture API process. Physical service
cleanup remains the shared guardian's responsibility, independent of job HTTP.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

from taskvalet.mixed_runner import verify_driver_context
from taskvalet.participation import Participant
from taskvalet.swarm_run import RunRefused
from taskvalet.tls import pinned_ca_context

from .tls_fixture import TLSFixture, cancel_network_job


def validate_transport(value: dict, root: Path) -> None:
    """Require the exact local fixture CA and origin; never infer client defaults."""
    if (
        not isinstance(value, dict)
        or value.get("format")
        not in {"task004.fixture-tls/v1", "task004.fixture-tls/v2"}
        or set(value)
        != (
            {"format", "origin", "ca_file", "ca_sha256", "route"}
            if value.get("format") == "task004.fixture-tls/v2"
            else {"format", "origin", "ca_file", "ca_sha256"}
        )
    ):
        raise RunRefused("Pinned fixture transport descriptor differs")
    url = urlsplit(value["origin"])
    if (
        url.scheme != "https"
        or url.hostname != "127.0.0.1"
        or not url.port
        or url.username
        or url.password
        or url.query
        or url.fragment
        or url.path
        or value["origin"] != f"https://127.0.0.1:{url.port}"
        or value["ca_file"] != str(root / "tls/ca.pem")
        or not re.fullmatch("[a-f0-9]{64}", value["ca_sha256"])
    ):
        raise RunRefused("Pinned fixture transport origin or CA differs")
    pinned_ca_context(Path(value["ca_file"]), value["ca_sha256"])
    if value["format"] == "task004.fixture-tls/v2":
        from .private_api_route import validate_route

        validate_route(root, value["route"], value["origin"])


def transport_descriptor(fixture: Any, budget: Any = None) -> dict | None:
    """Export only the existing TLS fixture's exact independently owned endpoint."""
    if not isinstance(fixture, TLSFixture):
        return None
    value = {
        "format": "task004.fixture-tls/v1",
        "origin": fixture.origin,
        "ca_file": str(fixture.ca_file),
        "ca_sha256": fixture.ca_sha256,
    }
    if hasattr(fixture, "route_owner"):
        if budget is None:
            raise RunRefused(
                "Private control route requires original prepared scope"
            )
        value["format"] = "task004.fixture-tls/v2"
        value["route"] = fixture.route_owner.bind(budget)
    validate_transport(value, fixture.root)
    return value


class AttachedTLSFixture(TLSFixture):
    """Client-only view of the existing API; teardown closes only new clients."""

    def __init__(self, root: Path, stack: ExitStack, transport: dict) -> None:
        """Keep the original endpoint and trust; never initialize another server."""
        validate_transport(transport, root)
        self.root, self._root, self.stack = root, root, stack
        self.project, self.prefix = (
            "fixture_native",
            "/api/v1/projects/fixture_native",
        )
        self.origin, self.ca_sha256 = (
            transport["origin"],
            transport["ca_sha256"],
        )
        self._clients_by_actor, self.credentials_by_actor = {}, {}
        self._process = None
        self.route = transport.get("route")

    def _client_options(self) -> dict:
        """Use the reviewed private route without adding controller IP access."""
        if self.route is None:
            return super()._client_options()
        import httpx

        from .private_api_route import validate_route

        validate_route(self.root, self.route, self.origin)
        context = self._tls_context()
        return {
            "verify": context,
            "transport": httpx.HTTPTransport(
                uds=self.route["socket"], verify=context, trust_env=False
            ),
        }

    def _start_server(self) -> None:
        """Retain external API ownership; never start another after refused contact."""


def read_network_attachment(context: dict, reference: dict) -> dict:
    """Read exact private metadata without requiring pre-work database snapshots."""
    from .shared_linux_attachment import _private_bytes

    if not isinstance(reference, dict) or set(reference) != {"path", "sha256"}:
        raise RunRefused("Original network attachment reference differs")
    path = Path(reference["path"])
    if (
        not path.is_absolute()
        or path != path.resolve()
        or not path.is_relative_to(Path(context["directory"]))
    ):
        raise RunRefused("Original attachment path differs from shared context")
    raw = _private_bytes(path, 1024**2)
    if hashlib.sha256(raw).hexdigest() != reference["sha256"]:
        raise RunRefused("Original network attachment byte pin differs")
    data = json.loads(raw)
    origin = verify_driver_context(context)
    root = Path(origin.host_state_root).parent
    if (
        data.get("format") != "task004.shared-linux-attachment/v2"
        or data.get("spec_sha256") != origin.spec.digest
        or data.get("trial_root") != str(root)
        or set(data.get("participants", {}))
        != {m.name for m in origin.spec.members}
    ):
        raise RunRefused("Original network attachment scope differs")
    validate_transport(data["transport"], root)
    validate_original_route(data["transport"], root, origin)
    return data


def validate_original_route(transport: dict, root: Path, origin: Any) -> None:
    """Retain the canonical original spec, boot and both cleanup cutoffs."""
    if transport["format"] != "task004.fixture-tls/v2":
        return
    from .private_api_route import validate_route

    scope = validate_route(root, transport["route"], transport["origin"])
    if (
        scope["spec_sha256"] != origin.spec.digest
        or scope["run_id"] != origin.spec.run_id
        or any(scope[k] != v for k, v in origin.lifetime.model_dump().items())
    ):
        raise RunRefused(
            "Control API route differs from original admitted lifetime"
        )


def original_journal(data: dict, member: Any) -> tuple[Path, dict]:
    """Validate the original journal binding without replaying pending work."""
    from .shared_linux_attachment import _private_bytes

    root = Path(data["trial_root"])
    saved = data["participants"][member.name]
    path = Path(saved["journal"])
    if not path.is_relative_to(root / member.name) or path != path.resolve():
        raise RunRefused("Original cleanup participant journal changed")
    state = json.loads(_private_bytes(path, 1024**2))
    if (
        state["url"] != data["transport"]["origin"]
        or state["project"] != member.binding.project
        or state["actor"] != member.binding.actor
        or state["run_id"] != saved["run_id"]
    ):
        raise RunRefused("Original cleanup participant binding changed")
    if (
        not saved["authorization"].startswith("Bearer ")
        or len(saved["authorization"]) <= 7
    ):
        raise RunRefused("Original participant credential descriptor differs")
    return path, saved


def cancel_attached_job(
    context: dict, data: dict, item: dict, timeout: float
) -> None:
    """Reopen only the original member journal and cancel its exact network job."""
    cutoff = time.monotonic() + timeout
    origin = verify_driver_context(context)
    member = next(m for m in origin.spec.members if m.name == item["member"])
    path, saved = original_journal(data, member)
    root = Path(data["trial_root"])
    with ExitStack() as stack:
        fixture = AttachedTLSFixture(root, stack, data["transport"])
        client = fixture.client(
            {
                "token": saved["authorization"].removeprefix("Bearer "),
                "actor": member.binding.actor,
            }
        )
        participant = Participant(client, path, compute=member.compute_binding)
        # Do not call resume: pending work is never replayed during stopping.
        left = cutoff - time.monotonic()
        if left <= 0:
            raise TimeoutError("Original attached job cleanup cutoff expired")
        cancel_network_job(
            participant._client,
            fixture.prefix,
            SimpleNamespace(specification=lambda: origin.spec),
            item,
            left,
        )
        if time.monotonic() >= cutoff:
            raise TimeoutError("Original attached job cleanup cutoff expired")


def probe_cleanup_transport(context: dict, data: dict, timeout: float) -> None:
    """Authenticate original members before declaring this guardian transport ready."""
    origin = verify_driver_context(context)
    cutoff = time.monotonic() + timeout
    with ExitStack() as stack:
        fixture = AttachedTLSFixture(
            Path(data["trial_root"]), stack, data["transport"]
        )
        for member in origin.spec.members:
            _, saved = original_journal(data, member)
            client = fixture.client(
                {
                    "token": saved["authorization"][7:],
                    "actor": member.binding.actor,
                }
            )
            left = cutoff - time.monotonic()
            if left <= 0:
                raise TimeoutError("Original transport readiness bound expired")
            response = client.get("/api/v1/auth/me", timeout=left)
            response.raise_for_status()
            identity = response.json()
            if (
                identity["actor"] != member.binding.actor
                or identity["role"] != "agent"
                or member.binding.project not in identity["projects"]
            ):
                raise RunRefused("Original cleanup credential identity differs")
            if time.monotonic() >= cutoff:
                raise TimeoutError("Original transport readiness bound expired")
