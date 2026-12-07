"""One synthetic controller/canceller child over the original ledger and real TLS API."""

from __future__ import annotations

import argparse
import json
import signal
import time
from contextlib import ExitStack
from pathlib import Path

from taskvalet.participation import Participant
from taskvalet.swarm_host.broker import MemberBroker
from taskvalet.swarm_host.inventory import Inventory
from taskvalet.swarm_host.notebook_profile import save_private
from taskvalet.swarm_run import ClockReading, RunLedger, RunRefused

from .tls_fixture import cancel_network_job


def main() -> None:
    """Submit once or cancel exact inventoried work; no model or arbitrary command route."""
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["submit", "cancel"])
    parser.add_argument("context", type=Path)
    args = parser.parse_args()
    RunLedger._check_private(args.context, directory=False)
    value = json.loads(args.context.read_text())
    ledger = RunLedger(Path(value["ledger"]))
    snapshot = ledger.snapshot()
    if (
        ledger.specification().digest != value["spec_sha256"]
        or snapshot["boot"] != value["boot"]
    ):
        raise RunRefused("Original synthetic child scope changed")
    ca_file = Path(value["ca_file"])
    role = value["member"]
    member = next(m for m in ledger.specification().members if m.name == role)

    def clock() -> ClockReading:
        """Retain the original synthetic boot label and current clock readings."""
        return ClockReading(value["boot"], time.monotonic(), time.time())

    signal.alarm(60)
    with ExitStack() as stack:
        if "transport" in value:
            from .private_api_route import validate_route
            from .shared_linux_attachment import _private_bytes
            from .shared_tls_attachment import AttachedTLSFixture

            root = Path(value["ledger"]).parents[1]
            transport = value["transport"]
            scope = validate_route(
                root, transport["route"], transport["origin"]
            )
            if scope["spec_sha256"] != ledger.specification().digest or any(
                scope[k] != snapshot[k]
                for k in snapshot
                if k == "boot" or k.endswith("_deadline")
            ):
                raise RunRefused("Original child control route scope differs")
            credential = json.loads(
                _private_bytes(Path(value["credential"]), 16384)
            )
            if (
                credential["actor"] != member.binding.actor
                or credential["url"] != transport["origin"]
            ):
                raise RunRefused("Original child credential scope differs")
            fixture = AttachedTLSFixture(root, stack, transport)
            participant = Participant(
                fixture.client(credential),
                Path(value["journal"]),
                compute=member.compute_binding,
            )
        else:
            participant = stack.enter_context(
                Participant.connect(
                    Path(value["journal"]),
                    credential_file=Path(value["credential"]),
                    ca_file=ca_file,
                    expected_ca_sha256=value["ca_sha256"],
                    compute=member.compute_binding,
                )
            )
        if participant.identity["actor"] != member.binding.actor:
            raise RunRefused("Original synthetic member changed")
        if args.action == "submit":
            broker = MemberBroker(ledger, value["tokens"], clock=clock)
            broker.attach(role, participant, member.compute_binding)
            result = broker.dispatch(
                role,
                value["tokens"][role],
                "invoke",
                value["request_id"],
                {
                    "name": "taskvalet_compute_submit",
                    "arguments": {
                        "task": member.binding.task,
                        "source": value["source"],
                    },
                },
            )
            if result["is_error"]:
                raise RunRefused("Synthetic child submission refused")
            save_private(
                Path(value["result"]), {"job": result["content"]["id"]}
            )
            print("submitted", flush=True)
            signal.pause()
        else:
            ledger.cancel()
            jobs = Inventory(ledger).resources("job")
            if any(item["member"] != role for item in jobs):
                raise RunRefused(
                    "Canceller has only one original member capability"
                )
            for item in jobs:
                cancel_network_job(
                    participant._client,
                    "/api/v1/projects/" + member.binding.project,
                    ledger,
                    item,
                    2,
                )
            save_private(
                Path(value["result"]),
                {
                    "jobs": [item["id"] for item in jobs],
                    "network_jobs_confirmed": True,
                    "physical_cleanup_attested": False,
                },
            )


if __name__ == "__main__":
    main()
