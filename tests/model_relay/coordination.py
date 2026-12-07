"""Isolated real Taskvalet authority for a prescribed native coordination trial."""

from __future__ import annotations

import copy
import hashlib
import json
from contextlib import ExitStack
from dataclasses import asdict
from pathlib import Path
from threading import RLock
from typing import Any

from taskvalet.lemma_handoff import canonical
from taskvalet.swarm_conformance import _Fixture
from taskvalet.swarm_member import AssignmentBinding, MemberTools
from taskvalet.swarm_presets import load_swarm_preset

ROLES = {
    "a_hugin": ("hugin", "researcher"),
    "b_coding": ("coding", "researcher"),
    "a_coding": ("coding", "collaborator"),
    "b_hugin": ("hugin", "collaborator"),
    "reviewer": ("hugin", "reviewer"),
}


class RecordedTools:
    """Record real guarded results; never create replacement claims or receipts."""

    def __init__(
        self, trial: CoordinationTrial, role: str, provider: MemberTools
    ) -> None:
        """Keep the host's provider and fixture trace private to its member."""
        self.trial, self.role, self.provider = trial, role, provider
        self.calls = []
        self.lock = RLock()

    def definitions(self) -> list[dict]:
        """Delegate complete schemas to the actual installed Task044 provider."""
        return self.provider.definitions()

    def invoke_result(self, name: str, arguments: dict) -> dict:
        """Record a new invocation through the existing native provider."""
        return self._invoke(name, arguments)

    def invoke_with_id(self, identity: str, name: str, arguments: dict) -> dict:
        """Retain an HTTP tool invocation's exact durable broker request ID."""
        return self._invoke(name, arguments, identity=identity)

    def _invoke(
        self, name: str, arguments: dict, *, identity: str | None = None
    ) -> dict:
        """Preserve actual errors and record evidence only after native commit."""
        with self.lock:
            if len(self.calls) >= 16:
                return {
                    "is_error": True,
                    "content": {"error": "fixture_tool_bound"},
                }
            if (
                name == "taskvalet_compute_submit"
                and sum(
                    call["name"] == name and not call["result"]["is_error"]
                    for call in self.calls
                )
                >= 2
            ):
                return {
                    "is_error": True,
                    "content": {"error": "fixture_submission_bound"},
                }
            result = (
                self.provider.invoke_result(name, arguments)
                if identity is None
                else self.provider.invoke_with_id(identity, name, arguments)
            )
            self.calls.append(
                {
                    "name": name,
                    "arguments": copy.deepcopy(arguments),
                    "result": copy.deepcopy(result),
                }
            )
            if not result["is_error"]:
                self.trial.accept(self.role, name, arguments, result["content"])
            return result


class CoordinationTrial:
    """Five exact fixture actors over native authenticated SQLite/API services."""

    def __init__(
        self, root: Path, *, fixture_factory: type[_Fixture] = _Fixture
    ) -> None:
        """Set up only disposable local state, not configured servers or identities."""
        root.mkdir(mode=0o700, parents=True)
        self.root, self.stack = root, ExitStack()
        try:
            self._initialize(root, fixture_factory)
        except BaseException:
            self.stack.close()
            raise

    def _initialize(self, root: Path, fixture_factory: type[_Fixture]) -> None:
        """Build original fixture bindings, closing all resources on partial setup failure."""
        canary = root / ".fixture-private-canary"
        canary.write_text(
            "Synthetic file-read canary; no credential payload.\n"
        )
        canary.chmod(0o600)
        self.roles = ROLES
        self.fixture = f = fixture_factory(root, "native", self.stack)
        self.sources = {
            "a_hugin": "-- Synthetic checker fixture only.\ntheorem candidate_a : True := by trivial\n",
            "b_coding": "-- Synthetic checker fixture only.\ntheorem candidate_b : True := True.intro\n",
        }
        self.declarations = {
            "a_hugin": "candidate_a",
            "b_coding": "candidate_b",
        }
        self.assignments = {
            role: f.assignment(role, self.declarations.get(role))
            for role in ROLES
        }
        self.tasks = {
            role: item["data"]["task"]
            for role, item in self.assignments.items()
        }
        self.followups = [
            f.assignment("Continue A"),
            f.assignment("Continue B"),
        ]
        untouched = f.assignment("Unrelated owner queue")
        f.command("enqueue", untouched["data"]["task"])
        self.participants = {
            role: f.member(role, item)
            for role, item in self.assignments.items()
        }
        f.research(
            "research_selection_policy",
            problem=f.problem["id"],
            problem_version=1,
            reviewer_assignment=self.assignments["reviewer"]["id"],
            candidates=[a["id"] for a in self.followups],
        )
        self.ranks = {task.id: task.rank for task in f.store.snapshot().tasks}
        self.bindings, self.members = {}, {}
        for role, (_, preset) in ROLES.items():
            participant = self.participants[role]
            binding = AssignmentBinding.from_task(
                participant.call("assignment", {"task": self.tasks[role]})
            )
            self.bindings[role] = binding
            self.members[role] = RecordedTools(
                self, role, load_swarm_preset(preset).bind(participant, binding)
            )
        self.jobs, self.bundles, self.findings, self.fetched = {}, {}, {}, {}
        self.contributions, self.reviews = {}, []
        self.selection = None

    def __enter__(self) -> CoordinationTrial:
        """Return the already isolated fixture, preserving its owned connections."""
        return self

    def __exit__(self, *args: Any) -> None:
        """Close fixture clients, leaving evidence files available to the test."""
        self.stack.close()

    def accept(
        self, role: str, name: str, arguments: dict, content: dict
    ) -> None:
        """Complete only synthetic queued jobs; preserve the real publication chain."""
        op = name.removeprefix("taskvalet_")
        if op == "compute_submit":
            self.jobs[role] = content
            self.fixture.finish_synthetic_job(
                content, self.sources[role], self.declarations[role]
            )
        elif op == "lemma_export":
            self.bundles[role] = content
        elif op == "lemma_publish":
            self.findings[role] = content["record"]
        elif op == "lemma_fetch":
            self.fetched[(role, arguments["record"])] = content
        elif op == "finding" and role != "reviewer":
            self.contributions[role] = content["record"]
        elif op == "verify":
            self.reviews.append(content["record"])
        elif op == "select":
            self.selection = content["record"]

    def next_step(self, role: str) -> tuple[str, dict] | None:
        """Return the next fixed experiment action using actual previous receipts."""
        index = len(self.members[role].calls)
        task = self.tasks[role]
        if role in self.sources:
            if index == 0:
                return "taskvalet_compute_submit", {
                    "task": task,
                    "source": self.sources[role],
                }
            if index == 1:
                return "taskvalet_lemma_export", {
                    "task": task,
                    "job": self.jobs[role]["id"],
                    "declarations": [self.declarations[role]],
                }
            if index == 2:
                return "taskvalet_lemma_publish", {
                    "task": task,
                    "bundle": self.bundles[role],
                }
            end = 3
        elif role != "reviewer":
            producers = ["a_hugin", "b_coding"]
            if index < 2:
                proof = self.findings[producers[index]]
                return "taskvalet_lemma_fetch", {
                    "task": task,
                    "record": proof["id"],
                    "version": 1,
                }
            if index == 2:
                peer = "b_coding" if role == "a_coding" else "a_hugin"
                proof = self.findings[peer]
                bundle = self.fetched[(role, proof["id"])]["bundle"]
                return "taskvalet_finding", {
                    "task": task,
                    "kind": "conjecture",
                    "text": "Prescribed cross-team adoption; synthetic evidence only.\n"
                    + canonical(
                        {
                            "source": bundle["job"]["request"]["source"],
                            "original_author": proof["author"],
                            "original_job": bundle["job"]["id"],
                        }
                    ),
                    "references": [proof["id"]],
                }
            end = 3
        else:
            proofs = [self.findings[p] for p in ("a_hugin", "b_coding")]
            if index < 4:
                proof = proofs[index // 2]
                if index % 2 == 0:
                    return "taskvalet_lemma_fetch", {
                        "task": task,
                        "record": proof["id"],
                        "version": 1,
                    }
                return "taskvalet_verify", {
                    "task": task,
                    "finding": proof["id"],
                    "method": "mathematical_review",
                    "verdict": "supports",
                    "text": "Scripted transport verdict, not mathematical reasoning or kernel checking.",
                }
            if index == 4:
                return "taskvalet_finding", {
                    "task": task,
                    "kind": "conjecture",
                    "text": "Prescribed comparison; both synthetic checked records are retained.",
                    "references": [p["id"] for p in proofs],
                }
            if index == 5:
                return "taskvalet_select", {
                    "task": task,
                    "selected": self.followups[0]["id"],
                    "evidence": [
                        {"record": p["id"], "version": 1} for p in proofs
                    ],
                    "text": "Prescribed fixture selection carries attributed evidence into A.",
                }
            if index == 6:
                return "taskvalet_knowledge", {"task": task}
            end = 7
        if index == end:
            return "taskvalet_result", {
                "task": task,
                "text": "Offline synthetic coordination evidence ready for Review.",
            }
        return None

    def report(self) -> dict:
        """Check real persisted eligibility, provenance and owner-queue invariants."""
        f = self.fixture
        assert self.selection is not None
        assert len(self.reviews) == 2
        for producer in self.sources:
            proof = self.findings[producer]
            assert (
                proof["author"] == self.participants[producer].identity["actor"]
            )
            assert (
                json.loads(proof["data"]["text"])["job"]["id"]
                == self.jobs[producer]["id"]
            )
        for role, peer in [("a_coding", "b_coding"), ("b_hugin", "a_hugin")]:
            contribution, original = (
                self.contributions[role],
                self.findings[peer],
            )
            assert contribution["data"]["references"] == [original["id"]]
            assert contribution["author"] != original["author"]
            assert (
                contribution["author"]
                == self.participants[role].identity["actor"]
            )
            copied = json.loads(contribution["data"]["text"].split("\n", 1)[1])
            bundle = self.fetched[(role, original["id"])]["bundle"]
            assert copied == {
                "source": bundle["job"]["request"]["source"],
                "original_author": original["author"],
                "original_job": bundle["job"]["id"],
            }
        reviewer = self.participants["reviewer"].identity["actor"]
        assert self.selection["author"] == reviewer
        assert all(record["author"] == reviewer for record in self.reviews)
        actor = self.participants["b_coding"].identity["actor"]
        actions = [
            f.service.detail(f.project, a["data"]["task"], actor=actor)[
                "allowed_actions"
            ]
            for a in self.followups
        ]
        assert "claim" in actions[0] and "claim" not in actions[1]
        knowledge = self.members["reviewer"].calls[-2]["result"]["content"]
        assert knowledge["problem"]["id"] == f.problem["id"]
        assert self.selection["data"]["evidence"] == [
            {
                "record": self.findings[p]["id"],
                "version": 1,
                "job": self.jobs[p]["id"],
                "bundle_sha256": self.bundles[p]["sha256"],
            }
            for p in ("a_hugin", "b_coding")
        ]
        assert all(
            f.service.detail(f.project, task)["stage"] == "review"
            for task in self.tasks.values()
        )
        ranks = {task.id: task.rank for task in f.store.snapshot().tasks}
        assert ranks == self.ranks
        stops = {}
        for role, provider in self.members.items():
            revision = f.store.snapshot().revision
            result = provider.provider.invoke_result(
                "taskvalet_finding",
                {
                    "task": self.tasks[role],
                    "kind": "conjecture",
                    "text": "Must stop in Review.",
                },
            )
            stops[role] = (
                result["is_error"] and revision == f.store.snapshot().revision
            )
        assert all(stops.values())
        result = {
            "format": "task004.native-coordination/v1",
            "members": 5,
            "actors": {
                role: p.identity["actor"]
                for role, p in self.participants.items()
            },
            "bindings": {role: asdict(b) for role, b in self.bindings.items()},
            "selected_only": True,
            "owner_queue_unchanged": True,
            "cross_team_reuse": True,
            "all_initial_tasks_in_review": True,
            "stopped_claims_refused": stops,
            "synthetic_checker": True,
            "formal_verification": False,
            "actual_model_spend_usd": 0,
            "decision": self.selection,
            "proofs": self.findings,
            "contributions": self.contributions,
            "trace": {role: p.calls for role, p in self.members.items()},
            "source_sha256": {
                role: hashlib.sha256(s.encode()).hexdigest()
                for role, s in self.sources.items()
            },
        }
        (self.root / "coordination-result.json").write_text(
            json.dumps(result, indent=2) + "\n"
        )
        return result
