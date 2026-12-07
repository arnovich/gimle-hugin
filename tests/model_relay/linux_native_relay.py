"""Independent fake-only native relay over the original canonical test ledger."""

from __future__ import annotations

import json
import signal
import sys
import threading
import time
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace

from taskvalet.swarm_host.fixture_services import save
from taskvalet.swarm_host.ipc import request
from taskvalet.swarm_host.linux import host_clock
from taskvalet.swarm_run import RunLedger, RunSpec

from .coordination_native import CoordinationProvider
from .metered_gateway import MeteredGateway
from .unix_relay import UnixRelay


class RemoteTrial:
    """Fetch bounded scripted planning state; keep all native authority in the broker."""

    def __init__(self, config: dict, role: str) -> None:
        """Use a distinct host-only planning capability and exact prepared member."""
        self.config, self.role = config, role

    def call(self, action: str):
        """No retries or alternate server is available after controller loss."""
        return request(
            Path(self.config["state_socket"]),
            {
                "token": self.config["state_token"],
                "action": action,
                "member": self.role,
                "request_id": "",
                "body": {},
            },
            timeout=2,
        )

    @property
    def members(self) -> dict:
        """Return a snapshot for the existing native feedback/schema validator."""
        value = self.call("state")
        return {
            self.role: SimpleNamespace(
                calls=value["calls"], definitions=lambda: value["definitions"]
            )
        }

    def next_step(self, role: str):
        """Use only that member's scripted action after observing prior feedback."""
        if role != self.role:
            raise ValueError("Wrong synthetic planning member")
        if (
            self.config.get("scenario") == "deadline"
            and "shared_context" not in self.config
        ):
            # Standalone deadline work remains read-only. Shared rehearsals
            # finish bounded work before their existing native-process hold.
            member = next(
                m for m in self.config["spec"]["members"] if m["name"] == role
            )
            return "taskvalet_knowledge", {"task": member["binding"]["task"]}
        return self.call("next")


class MultiplexCore:
    """Route five fixed fake providers through one original shared ledger."""

    def __init__(self, budget, cores: dict, *, uncertain: bool) -> None:
        """Keep dispatch separate from the original meter and reservation store."""
        self.budget, self.cores = budget, cores
        self.closed = threading.Event()
        self.drop_after_settle = uncertain
        for core in cores.values():
            core.closed = self.closed

    def delivery_loss(self, member: str, identity: str) -> None:
        """Record the actual settled-and-fenced injection, without credential data."""
        save(
            self.fault_receipt,
            {
                "phase": "fenced_after_settlement",
                "member": member,
                "request_id": identity,
                "spec_sha256": self.budget.spec.digest,
                "ledger": self.budget.ledger.snapshot(),
            },
        )

    def exchange(self, member: str, token: str, identity: str, body: dict):
        """Dispatch through the existing MeteredGateway reserve/settle checks."""
        return self.cores[member].exchange(member, token, identity, body)


def run(config: dict) -> None:
    """Own no live provider credentials and forward to no external origin."""
    stopped = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopped.set())
    signal.signal(signal.SIGINT, lambda *_: stopped.set())
    spec = RunSpec.model_validate_json(json.dumps(config["spec"]))
    budget = SimpleNamespace(
        spec=spec,
        ledger=RunLedger(Path(config["ledger"])),
        tokens=config["tokens"],
        clock=host_clock,
        prepared_roots=Path(config["prepared_roots"]),
    )
    if "shared_context" in config:
        from .shared_linux import clipped_clock

        budget.clock = clipped_clock(config["shared_context"], host_clock)
    with ExitStack() as stack:
        providers, cores = {}, {}
        for member in spec.members:
            trial = RemoteTrial(config, member.name)
            provider = stack.enter_context(
                CoordinationProvider(trial, member.name)
            )
            if config["scenario"] in {"deadline", "cancel", "controller-loss"}:
                original_validate = provider.validate

                def delayed(body, turn, validate=original_validate):
                    time.sleep(3)
                    return validate(body, turn)

                provider.validate = delayed
            providers[member.name] = provider
            cores[member.name] = MeteredGateway(
                budget,
                provider,
                claim_check=lambda role, trial=trial: trial.call("claim"),
            )
        core = MultiplexCore(
            budget, cores, uncertain=config["scenario"] == "uncertain"
        )
        core.fault_receipt = Path(config["receipt"]).with_name(
            "uncertain-fence.json"
        )
        relay = UnixRelay(core, path=Path(config["socket"]))
        relay.incarnation = config["incarnation"]
        stack.enter_context(relay)
        save(
            Path(config["ready"]),
            {"incarnation": relay.incarnation, "run": relay.run},
        )
        stopped.wait()
        save(
            Path(config["receipt"]),
            {
                "provider_calls": {
                    role: len(p.requests) for role, p in providers.items()
                },
                "errors": {role: p.errors for role, p in providers.items()},
                "model_spend_micro_usd": 0,
            },
        )


if __name__ == "__main__":
    run(json.loads(Path(sys.argv[1]).read_bytes()))
