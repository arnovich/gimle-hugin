"""Private, independently pinned checkpoint of an existing synthetic fixture."""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from taskvalet.mixed_runner import open_driver_run, verify_driver_context
from taskvalet.swarm_member import AssignmentBinding
from taskvalet.swarm_run import RunRefused


def _exclusive_json(path: Path, value: dict) -> None:
    """Publish private fixture state once without replacing a previous intent."""
    from taskvalet.swarm_run import RunLedger

    RunLedger._check_private(path.parent, directory=True)
    descriptor = os.open(
        path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600
    )
    with os.fdopen(descriptor, "w") as stream:
        json.dump(value, stream, sort_keys=True, allow_nan=False)
        stream.flush()
        os.fsync(stream.fileno())


def export_attachment(
    trial: Any, budget: Any, prepared: Path | None, path: Path
) -> str:
    """Checkpoint only an unused isolated fixture, retaining its original credentials."""
    import hashlib

    from .coordination import ROLES
    from .shared_tls_attachment import transport_descriptor

    f = trial.fixture
    transport = transport_descriptor(f, budget)
    if (
        (transport is None and f.origin != "https://conformance.example")
        or f.project != "fixture_native"
        or f.root != trial.root
        or set(trial.roles) != set(ROLES)
        or budget.ledger.specification() != budget.spec
        or budget.ledger.snapshot()["state"] != "prepared"
        or budget.ledger.snapshot()["calls"]
        or any(trial.members[r].calls for r in ROLES)
        or trial.jobs
        or trial.findings
        or budget.prepared_roots != prepared
    ):
        raise RunRefused(
            "Only the original unused synthetic fixture can be attached"
        )
    for member in budget.spec.members:
        participant = trial.participants[member.name]
        authorization = participant._client.headers["Authorization"]
        principal = f.auth.authenticate(authorization.removeprefix("Bearer "))
        if (
            principal.role != "agent"
            or principal.actor != member.binding.actor
            or trial.bindings[member.name] != member.binding
        ):
            raise RunRefused(
                "Only the original fixture agent credentials may attach"
            )
    value = {
        "format": "task004.shared-linux-attachment/v1",
        "spec_sha256": budget.spec.digest,
        "trial_root": str(trial.root),
        "prepared_roots": str(prepared) if prepared else None,
        "prepared_sha256": (
            hashlib.sha256(prepared.read_bytes()).hexdigest()
            if prepared
            else None
        ),
        "tokens": budget.tokens,
        "databases": {
            name: _fixture_database_pin(trial.root / name)
            for name in ("access.sqlite3", "tasks.sqlite3", "compute.sqlite3")
        },
        "fixture": {"worker": f.worker, "problem": f.problem},
        "trial": {
            name: getattr(trial, name)
            for name in (
                "sources",
                "declarations",
                "assignments",
                "tasks",
                "followups",
                "ranks",
            )
        },
        "participants": {
            name: {
                "journal": str(p._path),
                "authorization": p._client.headers["Authorization"],
            }
            for name, p in trial.participants.items()
        },
    }
    if transport is not None:
        value["format"] = "task004.shared-linux-attachment/v2"
        value["transport"] = transport
        value["fixture"]["worker_authorization"] = f.worker_client.headers[
            "Authorization"
        ]
        for saved in value["participants"].values():
            saved["run_id"] = json.loads(
                _private_bytes(Path(saved["journal"]), 1024**2)
            )["run_id"]
    _exclusive_json(path, value)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def restore_attachment(
    context: dict, path: Path, expected_sha256: str, *, clock: Any
) -> tuple:
    """Open exact existing fixture databases and journals without enrollment or claim."""
    import hashlib
    from contextlib import ExitStack

    from taskvalet.api import create_app
    from taskvalet.auth import Credentials
    from taskvalet.compute import ComputeQueue
    from taskvalet.participation import Participant
    from taskvalet.service import TaskService
    from taskvalet.sqlite_store import SQLiteStore
    from taskvalet.swarm_conformance import _Fixture
    from taskvalet.swarm_host.manager import HostRuns
    from taskvalet.swarm_presets import load_swarm_preset
    from taskvalet.swarm_run import RunLedger

    from .coordination import ROLES, CoordinationTrial, RecordedTools

    raw = _private_bytes(path, 1024**2)
    if hashlib.sha256(raw).hexdigest() != expected_sha256:
        raise RunRefused("Private shared attachment differs from pinned driver")
    data = json.loads(raw)
    fields = {
        "format",
        "spec_sha256",
        "trial_root",
        "prepared_roots",
        "prepared_sha256",
        "tokens",
        "databases",
        "fixture",
        "trial",
        "participants",
    }
    network = data.get("format") == "task004.shared-linux-attachment/v2"
    if network:
        fields.add("transport")
    origin = verify_driver_context(context)
    if (
        set(data) != fields
        or data["format"]
        not in {
            "task004.shared-linux-attachment/v1",
            "task004.shared-linux-attachment/v2",
        }
        or data["spec_sha256"] != origin.spec.digest
    ):
        raise RunRefused(
            "Shared fixture attachment differs from admitted context"
        )
    root = Path(data["trial_root"])
    if (
        not root.is_absolute()
        or root != root.resolve()
        or str(root / "canonical-host") != origin.host_state_root
    ):
        raise RunRefused("Original shared fixture root changed")
    for name, tables in (
        ("access.sqlite3", {"workspace", "credentials"}),
        ("tasks.sqlite3", {"projects", "tasks", "research"}),
        ("compute.sqlite3", {"compute_jobs", "compute_workers"}),
    ):
        RunLedger._check_private(root / name, directory=False)
        _check_fixture_database(root / name, tables)
        if _fixture_database_pin(root / name) != data["databases"].get(name):
            raise RunRefused("Original shared fixture database changed")
    ledger = open_driver_run(context, clock=clock)
    if ledger.snapshot()["state"] != "rehearsing" or ledger.snapshot()["calls"]:
        raise RunRefused("Shared fixture attachment is not unused admission")
    prepared = Path(data["prepared_roots"]) if data["prepared_roots"] else None
    if (
        prepared
        and hashlib.sha256(prepared.read_bytes()).hexdigest()
        != data["prepared_sha256"]
    ):
        raise RunRefused("Shared prepared roots changed")
    if set(data["participants"]) != set(ROLES) or any(
        m.binding.project != "fixture_native" for m in origin.spec.members
    ):
        raise RunRefused(
            "Only the original five synthetic participants may attach"
        )
    trial = CoordinationTrial.__new__(CoordinationTrial)
    trial.root, trial.stack, trial.roles = root, ExitStack(), ROLES
    try:
        if network:
            from .shared_tls_attachment import (
                AttachedTLSFixture,
                validate_original_route,
            )

            validate_original_route(data["transport"], root, origin)
            f = AttachedTLSFixture(root, trial.stack, data["transport"])
            trial.attachment_reference = {
                "path": str(path),
                "sha256": expected_sha256,
            }
        else:
            f = _Fixture.__new__(_Fixture)
        trial.fixture = f
        f.root, f.stack, f.project = root, trial.stack, "fixture_native"
        if not network:
            f.prefix, f.origin = (
                "/api/v1/projects/fixture_native",
                "https://conformance.example",
            )
        f.auth = Credentials(root / "access.sqlite3", "fixture-owner")
        f.store = SQLiteStore(f.project, "", root / "tasks.sqlite3")
        f.service = TaskService(
            {f.project: f.store},
            owner="fixture-owner",
            github=False,
            authorize=f.auth.authorize_command,
        )
        f.queue = ComputeQueue(root / "compute.sqlite3")
        f.service.compute = f.queue
        if not network:
            f.app = create_app(f.service, auth=f.auth, public_origin=f.origin)
        f.binding = origin.spec.members[0].compute_binding
        if f.binding is None or any(
            m.compute_binding != f.binding for m in origin.spec.members
        ):
            raise RunRefused("Original compute binding differs")
        f.worker, f.problem, f.synthetic_jobs, f.clients = (
            data["fixture"]["worker"],
            data["fixture"]["problem"],
            0,
            {},
        )
        if network:
            authorization = data["fixture"]["worker_authorization"]
            principal = f.auth.authenticate(
                authorization.removeprefix("Bearer ")
            )
            if principal.role != "compute_worker":
                raise RunRefused("Original synthetic worker credential differs")
            f.worker_client = f.client(
                {
                    "token": authorization.removeprefix("Bearer "),
                    "actor": principal.actor,
                }
            )
        for name in (
            "sources",
            "declarations",
            "assignments",
            "tasks",
            "followups",
            "ranks",
        ):
            setattr(trial, name, data["trial"][name])
        trial.participants, trial.bindings, trial.members = {}, {}, {}
        for member in origin.spec.members:
            role, saved = member.name, data["participants"][member.name]
            journal = Path(saved["journal"])
            if (
                not journal.is_relative_to(root / role)
                or journal != journal.resolve()
            ):
                raise RunRefused("Original participant journal changed")
            if not saved["authorization"].startswith("Bearer "):
                raise RunRefused("Synthetic participant transport refused")
            if network:
                from .shared_tls_attachment import original_journal

                original_journal(data, member)
            if json.loads(_private_bytes(journal, 1024**2)).get("pending"):
                raise RunRefused(
                    "Reconcile original pending work before attachment"
                )
            client = f.client(
                {
                    "token": saved["authorization"][7:],
                    "actor": member.binding.actor,
                }
            )
            participant = Participant(client, journal, compute=f.binding)
            if (
                AssignmentBinding.from_task(
                    participant.call(
                        "assignment", {"task": member.binding.task}
                    )
                )
                != member.binding
            ):
                raise RunRefused("Original shared participant claim changed")
            _register_original_worker(participant)
            trial.participants[role], trial.bindings[role] = (
                participant,
                member.binding,
            )
            trial.members[role] = RecordedTools(
                trial,
                role,
                load_swarm_preset(member.preset).bind(
                    participant, member.binding
                ),
            )
        trial.jobs, trial.bundles, trial.findings, trial.fetched = (
            {},
            {},
            {},
            {},
        )
        trial.contributions, trial.reviews, trial.selection = {}, [], None
        budget = SimpleNamespace(
            host=HostRuns(Path(origin.host_state_root), clock=clock),
            ledger=ledger,
            spec=origin.spec,
            clock=clock,
            prepared_roots=prepared,
            tokens=data["tokens"],
        )
        return trial, budget, prepared
    except BaseException:
        trial.stack.close()
        raise


def _register_original_worker(participant: Any) -> None:
    """Restore registration only; never replay a pending research or compute write."""
    from taskvalet.worker import checked, journal_lock

    with journal_lock(participant._path):
        state = json.loads(_private_bytes(participant._path, 1024**2))
        if state.get("pending"):
            raise RunRefused(
                "Reconcile original pending work before attachment"
            )
        prefix = participant._validate(state)
        registered = checked(
            participant._client.post(
                prefix + "/runs",
                json={
                    "run_id": state["run_id"],
                    "repository": state["repository"],
                },
            )
        )
        if any(
            registered[key] != state[value]
            for key, value in (
                ("id", "run_id"),
                ("actor", "actor"),
                ("project", "project"),
                ("repository", "repository"),
            )
        ):
            raise RunRefused("Original worker registration differs")


def driver_source(
    attachment: Path, expected_sha256: str, *, readiness_only: bool = False
) -> bytes:
    """Bind the private attachment in reviewed driver bytes, never in model arguments."""
    import re

    if (
        type(readiness_only) is not bool
        or not attachment.is_absolute()
        or not re.fullmatch("[a-f0-9]{64}", expected_sha256)
    ):
        raise ValueError("Pin an absolute attachment and independent digest")
    return (
        "from pathlib import Path\nfrom tests.model_relay.shared_linux import main\n"
        + f"main(attachment=Path({str(attachment)!r}), expected_sha256={expected_sha256!r}, readiness_only={readiness_only!r})\n"
    ).encode()


def _private_bytes(path: Path, maximum: int) -> bytes:
    """Read one bounded private regular inode without following a path replacement."""
    import stat

    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_mode & 0o077
            or not 0 < info.st_size <= maximum
        ):
            raise RunRefused("Private shared attachment file refused")
        raw = stream.read(maximum + 1)
    if len(raw) != info.st_size:
        raise RunRefused("Private shared attachment changed during read")
    return raw


def _check_fixture_database(path: Path, expected_tables: set[str]) -> None:
    """Refuse lost or empty fixture databases before any constructor can reseed them."""
    import sqlite3

    from taskvalet.swarm_run import RunLedger

    RunLedger._check_private(path, directory=False)
    with sqlite3.connect(
        path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.1
    ) as db:
        tables = {
            r[0]
            for r in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        if not expected_tables <= tables:
            raise RunRefused("Original shared fixture database is unavailable")


def _fixture_database_pin(path: Path) -> str:
    """Pin all unused fixture state, including authority rows and ancillary schema."""
    import hashlib
    import sqlite3

    from taskvalet.swarm_run import RunLedger

    RunLedger._check_private(path, directory=False)
    digest = hashlib.sha256()
    with sqlite3.connect(
        path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.1
    ) as db:
        for line in db.iterdump():
            digest.update(line.encode() + b"\n")
    return digest.hexdigest()
