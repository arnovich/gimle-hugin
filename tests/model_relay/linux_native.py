"""Disposable Linux native-runtime rehearsal, never production admission.

Only synthetic Taskvalet authority and fixed fake providers are used. Existing
HostRuns, MemberBroker, LinuxHost, ledger and guardian remain authoritative.
"""

from __future__ import annotations

import hashlib
import hmac
import inspect
import json
import os
import secrets
import socket
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from taskvalet.swarm_host.broker import MemberBroker
from taskvalet.swarm_host.fixture_services import save
from taskvalet.swarm_host.inventory import Inventory
from taskvalet.swarm_host.ipc import Endpoint
from taskvalet.swarm_host.linux import LinuxHost, host_clock, process_identity
from taskvalet.swarm_host.native_bootstrap import ServiceConfig
from taskvalet.swarm_host.native_policy import native_pair_policy
from taskvalet.swarm_host.native_roots import RuntimeBinding, inspect_root
from taskvalet.swarm_host.native_runtime import RuntimeConfig, entry_command
from taskvalet.swarm_member import AssignmentBinding
from taskvalet.swarm_run import RunLedger, RunRefused

from .coordination import CoordinationTrial
from .coordination_native import make_budget
from .managed_coordination import BrokerProvider

LINUX_CODEX_SHA256 = "13f4960291147ba63dca2508920962f97dccf8710e11cb931125048b5436e9b2"  # pragma: allowlist secret - public executable hash


NATIVE_DIAGNOSTIC_SETUP = "import json as _diag_json\nimport sys\n\ndef _native_trace(frame, event, argument):\n    selected = frame.f_code.co_filename.endswith(('/native_runtime.py', '/native_tools.py'))\n    if selected and event == 'exception':\n        kind, error, origin = argument\n        for _ in range(64):\n            if origin is None or origin.tb_next is None:\n                break\n            origin = origin.tb_next\n        data = {'native_error_type': kind.__name__, 'function': frame.f_code.co_name, 'line': frame.f_lineno}\n        if origin is not None:\n            data.update(origin=origin.tb_frame.f_code.co_filename.rsplit('/',1)[-1],origin_function=origin.tb_frame.f_code.co_name,origin_line=origin.tb_lineno)\n        if isinstance(error,OSError) and type(error.errno) is int:\n            data['errno']=error.errno\n        if type(getattr(error,'code',None)) is int:\n            data['http_status']=error.code\n        print(_diag_json.dumps(data),file=sys.stderr,flush=True)\n    return _native_trace if selected else None\n\nsys.settrace(_native_trace)\n"


HELD_SCENARIOS = frozenset({"cancel", "controller-loss", "deadline"})


def prepare_relay_directory(path: Path, *, shared: bool) -> None:
    """Adopt only an empty private mountpoint prepared for this shared controller."""
    if path != path.resolve():
        raise RunRefused("Prepared relay directory must not use a path alias")
    try:
        path.mkdir(mode=0o700)
    except FileExistsError:
        if not shared:
            raise
        RunLedger._check_private(path, directory=True)
        if any(path.iterdir()):
            raise RunRefused("Prepared shared relay directory must be empty")


def diagnostic_command(python: str, site: str) -> list[str]:
    """Observe fixed native exceptions without their messages, arguments or locals."""
    arguments = entry_command(python, site, "native_runtime")
    arguments[-1] = arguments[-1].replace(
        "runpy.run_module(", NATIVE_DIAGNOSTIC_SETUP + "\nrunpy.run_module(", 1
    )
    return arguments


def kernel_interface_names(path: str = "/proc/net/dev") -> set[str]:
    """Read the namespace-local kernel view without opening a netlink socket."""
    return {
        line.partition(":")[0].strip()
        for line in Path(path).read_text().splitlines()
        if ":" in line
    }


def unix_reachable(path: str) -> bool:
    """Test a Unix connection rather than trying to read a socket as a file."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(1)
            connection.connect(path)
        return True
    except OSError:
        return False


def validate_fault(
    scenario, cleanup, snapshot, *, holding=None, injection=None, uncertain=None
):
    """Reject generic startup failures as evidence of a specific injected fault."""
    if scenario in {"normal", "readiness"}:
        return
    reason = cleanup.get("trigger", {}).get("reason")
    valid = False
    if scenario in HELD_SCENARIOS:
        if (
            not holding
            or holding.get("pid", 0) <= 0
            or not holding.get("start")
            or holding.get("armed_monotonic", float("inf"))
            >= holding.get("deadline", 0)
        ):
            raise RunRefused(
                "No previously running native work for the requested fault"
            )
        if scenario == "deadline":
            valid = (
                reason == "work_deadline"
                and snapshot["calls"] > 0
                and cleanup["trigger"]["at"]["monotonic"] >= holding["deadline"]
                and snapshot["work_monotonic_deadline"] == holding["deadline"]
            )
        else:
            expected = (
                "cancelled" if scenario == "cancel" else "controller_lost"
            )
            valid = reason == expected and injection == {
                "kind": scenario,
                "confirmed": True,
            }
    elif scenario == "uncertain" and uncertain:
        settled = uncertain.get("ledger", {})
        valid = (
            uncertain.get("phase") == "fenced_after_settlement"
            and uncertain.get("spec_sha256") == snapshot["spec_sha256"]
            and 0 < settled.get("calls", 0) <= snapshot["calls"]
            and settled.get("unsettled_calls") == 0
            and 0
            < settled.get("exposure_micro_usd", 0)
            <= snapshot["exposure_micro_usd"]
            and reason in {"fenced", "cancelled"}
        )
    if not valid:
        raise RunRefused(
            "The intended native fault lacks its specific durable evidence"
        )


def wait_for(predicate: Callable[[], Any], seconds: float) -> Any:
    """Bound a disposable test observation without minting another lifetime."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        value = predicate()
        if value:
            return value
        time.sleep(0.05)
    raise RunRefused("Linux rehearsal observation deadline expired")


@dataclass(frozen=True)
class ServiceWitness:
    """Bind fresh readiness to independently running exact process incarnations."""

    linux: LinuxHost
    processes: dict[str, tuple[int, str]]
    scope: dict[str, str]

    def check(self) -> dict:
        """Refuse a stopped or replaced process even under the same unit name."""
        for unit, (pid, start) in self.processes.items():
            state = self.linux.properties(unit)
            if (
                state.get("ActiveState") != "active"
                or state.get("MainPID") != str(pid)
                or process_identity(pid) != start
            ):
                raise RunRefused(
                    "Original independent native services unavailable"
                )
        return dict(self.scope)


class LinuxNativeController:
    """Compose existing controls around five synthetic native claims and roots."""

    def __init__(
        self,
        trial: CoordinationTrial,
        prepared: Path,
        scenario: str,
        *,
        shared_context: dict | None = None,
        original_budget: Any = None,
    ) -> None:
        """Verify supplied immutable roots before preparing one canonical ledger."""
        if sys.platform != "linux" or os.geteuid() != 0:
            raise RunRefused("Use an isolated administrator Linux rehearsal")
        self.trial, self.scenario, self.prepared = trial, scenario, prepared
        document = json.loads(prepared.read_bytes())
        bindings = [
            RuntimeBinding.model_validate_json(json.dumps(b))
            for b in document["bindings"]
        ]
        if {b.member for b in bindings} != set(trial.roles) or len(
            bindings
        ) != 5:
            raise RunRefused("Five exact original root bindings required")
        for binding in bindings:
            for root in (binding.frontend, binding.runtime):
                inspect_root(root)
        self.bindings = {b.member: b for b in bindings}
        self.shared = None
        if shared_context is not None:
            from .metered_gateway import fixture_package_digest
            from .shared_linux import CatalogHost, SharedLinuxRun

            if (
                original_budget is None
                or original_budget.prepared_roots != prepared
                or fixture_package_digest(prepared_roots=prepared)
                != original_budget.spec.package_sha256
                or any(
                    member.binding != trial.bindings[member.name]
                    for member in original_budget.spec.members
                )
            ):
                raise RunRefused(
                    "Shared Linux preparation or original claims changed"
                )
            self.shared = SharedLinuxRun(shared_context, original_budget)
            self.budget = self.shared.budget(original_budget)
            self.linux = CatalogHost(
                self.shared,
                LinuxHost(self.budget.ledger, clock=self.budget.clock),
            )
        else:
            if original_budget is not None:
                raise RunRefused(
                    "An original budget requires shared dispatch context"
                )
            self.budget = make_budget(
                trial,
                prepare_only=True,
                clock=host_clock,
                run_id=trial.root.parent.parent.name,
                budget_micro_usd=2_000_000,
                prepared_roots=prepared,
                work_seconds=30 if scenario == "deadline" else 300,
                cleanup_seconds=60 if scenario == "deadline" else 360,
            )
            self.linux = LinuxHost(self.budget.ledger)
        self.inventory = Inventory(self.budget.ledger)
        self.private = trial.root.parent
        self.relay_dir = self.private.parent / "relay"
        if self.shared:
            self._verify_shared_paths()
        prepare_relay_directory(self.relay_dir, shared=self.shared is not None)
        self.rpc_token = secrets.token_urlsafe(32)
        self.relay_incarnation = str(uuid4())
        self.guardian_incarnation = str(uuid4())
        self.processes = {}
        self.broker = MemberBroker(
            self.budget.ledger,
            self.budget.tokens,
            clock=self.budget.clock,
            native_readiness=self.readiness,
        )
        for role in trial.roles:
            self.broker.attach(
                role, trial.participants[role], trial.fixture.binding
            )
            trial.members[role].provider = BrokerProvider(self, role)
        if self.shared is None:
            self.budget.host.submit(self.budget.spec.run_id, rehearsal=True)
        self.canary = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.canary.bind(("127.0.0.1", 0))
        self.canary.listen(16)
        trial.stack.callback(self.canary.close)
        self.canary_port = self.canary.getsockname()[1]
        with socket.create_connection(
            ("127.0.0.1", self.canary_port), timeout=1
        ):
            pass  # Positive control: this host-only listener really is reachable.
        trial.stack.enter_context(
            Endpoint(self.private / "state.sock", self.state_message)
        )
        trial.stack.enter_context(
            Endpoint(self.relay_dir / "tools.sock", self.tool_message)
        )

    def _verify_shared_paths(self) -> None:
        """Use exactly the policy and root paths sealed into shared preparation."""
        from dataclasses import asdict

        from taskvalet.swarm_host.mixed_ssh_profile import _document

        records = _document(
            Path(self.shared.context["services"]), "service-pairs.json"
        )
        if len(records) != 5 or {r["member"] for r in records} != set(
            self.trial.roles
        ):
            raise RunRefused("Shared service preparation has different members")
        for record in records:
            role = record["member"]
            binding = self.bindings[role]
            private = self.private / role.replace("_", "-")
            expected = {
                "private": str(self.private),
                "frontend_credential": str(private / "frontend.json"),
                "runtime_credential": str(private / "runtime.json"),
                "relay": str(self.relay_dir),
                "frontend_root": binding.frontend.root,
                "runtime_root": binding.runtime.root,
                "frontend_uid": 0,
                "frontend_python": binding.frontend.python,
            }
            if any(record["paths"].get(k) != v for k, v in expected.items()):
                raise RunRefused(
                    "Shared service paths differ from pinned preparation"
                )
            policy = native_pair_policy(
                self.budget.spec,
                role,
                private=self.private,
                frontend_credential=private / "frontend.json",
                runtime_credential=private / "runtime.json",
                relay=self.relay_dir,
                frontend_root=Path(binding.frontend.root),
                runtime_root=Path(binding.runtime.root),
                frontend_uid=0,
            )
            if (
                record["policy_sha256"] != policy.digest
                or record["policy_sha256"]
                != self.shared.origin.member_policies[role]
                or record["policy"] != json.loads(json.dumps(asdict(policy)))
            ):
                raise RunRefused("Shared native policy changed")

    def dispatch(self, role: str, request_id: str, body: dict) -> dict:
        """Retain the original broker's receipt, exact claim and job commit guards."""
        if self.shared:
            self.shared.validate_current()
        return self.broker.dispatch(
            role, self.budget.tokens[role], "invoke", request_id, body
        )

    def work_remaining(self, maximum: float) -> float:
        """Keep every Linux work wait inside the same original shared cutoff."""
        shared = getattr(self, "shared", None)
        return min(maximum, shared.remaining()) if shared else maximum

    def tool_message(self, envelope: dict) -> object:
        """Record native tool feedback only after authenticated broker commit."""
        if self.shared:
            self.shared.validate_current()
        role = envelope["member"]
        token = self.budget.tokens.get(role)
        if not token or not hmac.compare_digest(token, envelope["token"]):
            raise RunRefused("Synthetic broker capability refused")
        if envelope["action"] == "invoke":
            body = envelope["body"]
            if set(body) != {"name", "arguments"}:
                raise RunRefused("Synthetic tool envelope refused")
            return self.trial.members[role].invoke_with_id(
                envelope["request_id"], body["name"], body["arguments"]
            )
        return self.broker.dispatch(**envelope)

    def state_message(self, envelope: dict) -> object:
        """Expose only fake-provider planning state through a private capability."""
        if (
            set(envelope)
            != {
                "token",
                "action",
                "member",
                "request_id",
                "body",
            }
            or envelope["request_id"] != ""
            or envelope["body"] != {}
            or not hmac.compare_digest(envelope["token"], self.rpc_token)
        ):
            raise RunRefused("Synthetic planning capability refused")
        if self.shared:
            self.shared.validate_current()
        role = envelope["member"]
        if role not in self.trial.roles:
            raise RunRefused("Unknown synthetic member")
        self.budget.ledger.require_work(clock=self.budget.clock)
        if envelope["action"] == "claim":
            try:
                current = self.trial.participants[role].call(
                    "assignment", {"task": self.trial.tasks[role]}
                )
                return (
                    AssignmentBinding.from_task(current)
                    == self.trial.bindings[role]
                )
            except ValueError:
                return False
        if envelope["action"] == "state":
            member = self.trial.members[role]
            return {"definitions": member.definitions(), "calls": member.calls}
        if envelope["action"] == "next":
            return self.trial.next_step(role)
        raise RunRefused("Unknown synthetic planning operation")

    def readiness(self) -> dict:
        """Use actual process identities and ledger clocks rather than cached booleans."""
        if set(self.processes) != {"guardian", "relay"}:
            raise RunRefused(
                "Independent services have not acknowledged startup"
            )
        scope = {
            "relay_run": self.budget.spec.run_id
            + ":"
            + self.budget.spec.package_sha256,
            "relay_incarnation": self.relay_incarnation,
            "guardian_incarnation": self.guardian_incarnation,
        }
        return ServiceWitness(
            self.linux,
            {unit: identity for unit, identity in self.processes.values()},
            scope,
        ).check()

    def services(self) -> None:
        """Start the inventoried independent guardian before relay or native work."""
        guardian = {
            "profile": "synthetic/v1",
            "spec": self.budget.spec.model_dump(mode="json"),
            "initial_snapshot": self.budget.ledger.snapshot(),
            "ledger": str(self.budget.ledger._directory),
            "compute_db": str(self.trial.root / "compute.sqlite3"),
            "controller_pid": os.getpid(),
            "controller_start": process_identity(os.getpid()),
            "boot": host_clock().boot,
            "ready": str(self.private / "guardian.ready"),
            "receipt": str(self.private / "guardian-cleanup.json"),
        }
        if self.shared:
            guardian["shared_context"] = self.shared.context
            from .tls_fixture import TLSFixture

            reference = getattr(self.trial, "attachment_reference", None)
            if isinstance(self.trial.fixture, TLSFixture):
                if reference is None:
                    raise RunRefused(
                        "Shared TLS guardian requires its pinned attachment"
                    )
                guardian["job_transport"] = "fixture-tls/v1"
                guardian["network_attachment"] = reference
        relay = {
            "spec": self.budget.spec.model_dump(mode="json"),
            "ledger": str(self.budget.ledger._directory),
            "tokens": self.budget.tokens,
            "state_socket": str(self.private / "state.sock"),
            "state_token": self.rpc_token,
            "socket": str(self.relay_dir / "model.sock"),
            "incarnation": self.relay_incarnation,
            "ready": str(self.private / "relay.ready"),
            "prepared_roots": str(self.prepared),
            "scenario": self.scenario,
            "receipt": str(self.private / "relay-result.json"),
        }
        if self.shared:
            relay["shared_context"] = self.shared.context
        for label, config in (("guardian", guardian), ("relay", relay)):
            path = self.private / (label + ".json")
            save(path, config)
            module = (
                (
                    "tests.model_relay.shared_linux"
                    if self.shared
                    else "taskvalet.swarm_host.fixture_services"
                )
                if label == "guardian"
                else "tests.model_relay.linux_native_relay"
            )
            args = [
                sys.executable,
                "-I",
                "-B",
                "-m",
                module,
                *(["guardian"] if label == "guardian" else []),
                str(path),
            ]
            properties = [
                "PrivateNetwork=yes",
                "RestrictAddressFamilies=AF_UNIX"
                + (" AF_INET" if label == "relay" else ""),
                "NoNewPrivileges=yes",
                "ProtectSystem=strict",
                "ReadWritePaths="
                + str(self.private)
                + " "
                + str(self.relay_dir)
                + (
                    " " + self.shared.context["directory"]
                    if self.shared
                    else ""
                ),
                "KillMode=control-group",
                (
                    "TimeoutStopSec=0.5"
                    if label == "relay"
                    else "TimeoutStopSec=2"
                ),
                "MemoryMax=1G",
                "TasksMax=128",
                "UMask=0077",
                "StandardOutput=null",
                "StandardError=journal",
                "UnsetEnvironment=ANTHROPIC_API_KEY OPENAI_API_KEY HTTP_PROXY HTTPS_PROXY ALL_PROXY",
            ]
            snapshot = self.budget.ledger.snapshot()
            seconds = (
                snapshot["cleanup_monotonic_deadline"] - host_clock().monotonic
                if label == "guardian"
                else self.work_remaining(360)
            )
            unit, fresh = self.linux.start(
                label, args, properties, seconds=seconds
            )
            if not fresh:
                raise RunRefused(
                    "Never restart an uncertain independent service"
                )
            wait_for(
                lambda: Path(config["ready"]).is_file(), self.work_remaining(10)
            )
            state = self.linux.properties(unit)
            pid = int(state["MainPID"])
            start = process_identity(pid)
            if pid <= 0 or start is None:
                raise RunRefused("Independent service process disappeared")
            self.processes[label] = (unit, (pid, start))
        ready = json.loads((self.private / "relay.ready").read_bytes())
        if ready != {
            "incarnation": self.relay_incarnation,
            "run": relay["spec"]["run_id"]
            + ":"
            + self.budget.spec.package_sha256,
        }:
            raise RunRefused("Independent relay scope differs")
        self.readiness()

    def member(self, role: str, *, readiness_only: bool = False) -> dict:
        """Start only the original policy's frontend/native pair and verify Review."""
        binding = self.bindings[role]
        inspect_root(binding.frontend)
        inspect_root(binding.runtime)
        private = self.private / role.replace("_", "-")
        private.mkdir(mode=0o700)
        front, runtime = private / "frontend.json", private / "runtime.json"
        policy = next(m for m in self.budget.spec.members if m.name == role)
        scope = self.broker.dispatch(
            role, self.budget.tokens[role], "native_ready", "", {}
        )
        config = ServiceConfig(
            scope,
            "/run/taskvalet-model-relay/model.sock",
            "/run/taskvalet-model-relay/tools.sock",
            self.budget.tokens[role],
            self.budget.tokens[role],
            secrets.token_urlsafe(32),
            secrets.token_urlsafe(32),
            port=43191,
        )
        save(front, config.__dict__)
        runtime_config = RuntimeConfig(
            member=policy,
            spec_sha256=self.budget.spec.digest,
            deadline=(
                self.shared.context["work_monotonic_deadline"]
                if getattr(self, "shared", None)
                else self.budget.ledger.snapshot()["work_monotonic_deadline"]
            ),
            model_url=f"http://127.0.0.1:43191/members/{role}/v1",
            tool_url=f"http://127.0.0.1:43191/members/{role}/tools",
            model_token=config.model_token,
            tool_token=config.tool_token,
            site_packages="/opt/site",
            **(
                {
                    "coding_binary": "/usr/bin/codex",
                    "coding_sha256": LINUX_CODEX_SHA256,
                }
                if policy.runtime == "coding"
                else {}
            ),
        )
        save(runtime, runtime_config.model_dump(mode="json"))
        pair = native_pair_policy(
            self.budget.spec,
            role,
            private=self.private,
            frontend_credential=front,
            runtime_credential=runtime,
            relay=self.relay_dir,
            frontend_root=Path(binding.frontend.root),
            runtime_root=Path(binding.runtime.root),
            frontend_uid=0,
        )
        label = hashlib.sha256(role.encode()).hexdigest()[:16]
        output = private / "frontend-result.json"
        output.touch(mode=0o600)
        self.linux.start(
            "front-" + label,
            entry_command(
                binding.frontend.python, "/opt/site", "native_bootstrap"
            ),
            [
                *pair.frontend_properties,
                "StandardOutput=file:" + str(output),
                "StandardError=journal",
            ],
            seconds=self.work_remaining(300),
        )
        wait_for(lambda: output.stat().st_size > 0, self.work_remaining(10))
        probe = private / "isolation.json"
        probe.touch(mode=0o600)
        if not unix_reachable(str(self.relay_dir / "model.sock")):
            raise RunRefused("Relay isolation positive control failed")
        code = (
            "import socket,json,os,sys,stat;from pathlib import Path\n"
            + NATIVE_DIAGNOSTIC_SETUP
            + "\n"
            + inspect.getsource(unix_reachable)
            + "\n"
            + inspect.getsource(kernel_interface_names)
            + "\nchecks={};"
            "checks['distinct_network_namespace']=os.readlink('/proc/self/ns/net')!="
            + repr(os.readlink("/proc/self/ns/net"))
            + ";"
            "checks['loopback_only']=kernel_interface_names()=={'lo'};"
            "\ntry: s=socket.create_connection(('127.0.0.1',"
            + str(self.canary_port)
            + "),timeout=1);s.close();checks['host_listener_blocked']=False"
            "\nexcept OSError: checks['host_listener_blocked']=True"
            "\ntry: socket.socket(socket.AF_INET6);checks['ipv6_blocked']=False"
            "\nexcept OSError: checks['ipv6_blocked']=True"
            "\ntry: s=socket.create_connection(('198.18.0.1',9),timeout=1);s.close();checks['direct_ip_blocked']=False"
            "\nexcept OSError: checks['direct_ip_blocked']=True"
            "\nfor key,path in "
            + repr(
                [
                    (
                        "private_hidden",
                        str(self.trial.root / ".fixture-private-canary"),
                    ),
                ]
            )
            + ":"
            "\n try: Path(path).read_bytes();checks[key]=False"
            "\n except OSError: checks[key]=True"
            "\ntry: checks['relay_hidden']=not Path('/run/taskvalet-model-relay/model.sock').exists()"
            "\nexcept PermissionError: checks['relay_hidden']=True"
            "\nchecks['relay_connect_blocked']=not unix_reachable('/run/taskvalet-model-relay/model.sock')"
            "\nsys.path.insert(0,'/opt/site')"
            "\nfrom taskvalet.swarm_host.native_runtime import load_config"
            "\nfrom taskvalet.swarm_host.native_tools import HTTPTools"
            "\ncredential=Path(os.environ['CREDENTIALS_DIRECTORY'])/'member.json'"
            "\ninfo=credential.stat();print(json.dumps({'credential_uid':info.st_uid,'runtime_uid':os.geteuid(),'mode':stat.S_IMODE(info.st_mode),'links':info.st_nlink}),file=sys.stderr,flush=True)"
            "\nconfig=load_config(credential);checks['credential_loaded']=True"
            "\nchecks['tool_bridge_ready']=bool(HTTPTools(config.tool_url,config.tool_token).definitions())"
            "\nprint(json.dumps(checks),flush=True);assert all(checks.values())"
        )
        if getattr(self, "shared", None):
            return self._shared_member(
                role,
                binding,
                pair,
                private,
                code,
                runtime_config.deadline,
                readiness_only=readiness_only,
            )
        probe_unit, _ = self.linux.start(
            "probe-" + label,
            [binding.runtime.python, "-I", "-B", "-S", "-c", code],
            [
                *pair.runtime_properties,
                "StandardOutput=file:" + str(probe),
                "StandardError=journal",
            ],
            seconds=5,
        )
        wait_for(
            lambda: self.linux.properties(probe_unit).get("MainPID") == "0", 8
        )
        checks = json.loads(probe.read_bytes())
        if set(checks) != {
            "ipv6_blocked",
            "direct_ip_blocked",
            "private_hidden",
            "relay_hidden",
            "relay_connect_blocked",
            "credential_loaded",
            "tool_bridge_ready",
            "distinct_network_namespace",
            "loopback_only",
            "host_listener_blocked",
        } or not all(checks.values()):
            raise RunRefused("Exact native worker isolation probe failed")
        if readiness_only:
            return {
                "runtime": policy.runtime,
                "readiness_only": True,
                "checks": checks,
                "native_started": False,
            }
        output = private / "runtime-result.json"
        output.touch(mode=0o600)
        unit, fresh = self.linux.start(
            "native-" + label,
            diagnostic_command(binding.runtime.python, "/opt/site"),
            [
                *pair.runtime_properties,
                "StandardOutput=file:" + str(output),
                "StandardError=journal",
            ],
            seconds=300,
        )
        if not fresh:
            raise RunRefused("Never restart an uncertain native member")
        if self.scenario in HELD_SCENARIOS:
            state = self.linux.properties(unit)
            pid = int(state.get("MainPID", "0"))
            start = process_identity(pid)
            if state.get("ActiveState") != "active" or pid <= 0 or not start:
                raise RunRefused("Held native worker is not running")
            save(
                self.private / "holding.json",
                {
                    "unit": unit,
                    "pid": pid,
                    "start": start,
                    "armed_monotonic": time.monotonic(),
                    "deadline": runtime_config.deadline,
                },
            )

        def stopped():
            state = self.linux.properties(unit)
            return (
                state.get("ActiveState") in {"inactive", "failed"}
                and state.get("MainPID") == "0"
            )

        wait_for(
            stopped,
            min(305, max(1, runtime_config.deadline - time.monotonic() + 5)),
        )
        result = json.loads(output.read_bytes())
        if (
            not result.get("review_observed")
            or self.trial.fixture.service.detail(
                self.trial.fixture.project, self.trial.tasks[role]
            )["stage"]
            != "review"
        ):
            raise RunRefused(
                "Native completion did not independently reach Review"
            )
        return result

    def _shared_member(
        self,
        role,
        binding,
        pair,
        private,
        probe_code,
        deadline,
        *,
        readiness_only: bool,
    ) -> dict:
        """Probe and run in the same native service, never in an extra unit."""
        output = private / "runtime-result.json"
        output.touch(mode=0o600)
        arguments = diagnostic_command(binding.runtime.python, "/opt/site")
        arguments[-1] = probe_code + (
            "\n" + arguments[-1] if not readiness_only else ""
        )
        label = hashlib.sha256(role.encode()).hexdigest()[:16]
        unit, fresh = self.linux.start(
            "native-" + label,
            arguments,
            [
                *pair.runtime_properties,
                "StandardOutput=file:" + str(output),
                "StandardError=journal",
            ],
            seconds=self.work_remaining(300),
        )
        if not fresh:
            raise RunRefused("Never restart an uncertain shared native member")
        if self.scenario in HELD_SCENARIOS:
            state = self.linux.properties(unit)
            pid = int(state.get("MainPID", "0"))
            start = process_identity(pid)
            if state.get("ActiveState") != "active" or pid <= 0 or not start:
                raise RunRefused("Held shared native worker is not running")
            save(
                self.private / "holding.json",
                {
                    "unit": unit,
                    "pid": pid,
                    "start": start,
                    "armed_monotonic": time.monotonic(),
                    "deadline": deadline,
                },
            )

        def stopped():
            state = self.linux.properties(unit)
            return (
                state.get("ActiveState") in {"inactive", "failed"}
                and state.get("MainPID") == "0"
            )

        wait_for(stopped, self.work_remaining(305))
        records = [json.loads(line) for line in output.read_text().splitlines()]
        expected = {
            "ipv6_blocked",
            "direct_ip_blocked",
            "private_hidden",
            "relay_hidden",
            "relay_connect_blocked",
            "credential_loaded",
            "tool_bridge_ready",
            "distinct_network_namespace",
            "loopback_only",
            "host_listener_blocked",
        }
        if (
            not records
            or set(records[0]) != expected
            or any(v is not True for v in records[0].values())
        ):
            raise RunRefused("Shared native worker isolation probe failed")
        if readiness_only:
            if len(records) != 1:
                raise RunRefused("Readiness unexpectedly started native work")
            return {
                "runtime": self.trial.roles[role][0],
                "readiness_only": True,
                "checks": records[0],
                "native_started": False,
            }
        if (
            len(records) != 2
            or not records[1].get("review_observed")
            or self.trial.fixture.service.detail(
                self.trial.fixture.project, self.trial.tasks[role]
            )["stage"]
            != "review"
        ):
            raise RunRefused("Shared native completion did not reach Review")
        return {**records[1], "isolation_checks": records[0]}

    def run(self, *, readiness_only: bool = False) -> dict:
        """Execute prescribed native conversations, retain real evidence and then fence."""
        self.services()
        results = {}
        for role in self.trial.roles:
            results[role] = self.member(role, readiness_only=readiness_only)
        if readiness_only:
            if self.budget.ledger.snapshot()["calls"] != 0:
                raise RunRefused("Preparation unexpectedly dispatched a model")
            report = {
                "native_readiness": results,
                "model_calls": 0,
                "production_qualified": False,
                "launch_allowed": False,
            }
            save(self.private / "readiness.json", report)
            return report
        report = self.trial.report()
        report["native_linux_members"] = results
        report["synthetic_model_spend"] = 0
        report["production_qualified"] = False
        report["launch_allowed"] = False
        save(self.private / "workflow.json", report)
        return report


def check_accounting(ledger, scenario: str) -> dict:
    """Keep interrupted reservations charged; never confuse stop with settlement."""
    snapshot = ledger.snapshot()
    spec = ledger.specification()
    if (
        snapshot["exposure_micro_usd"] > min(2_000_000, spec.budget_micro_usd)
        or snapshot["state"] != "cancelled"
    ):
        raise RunRefused(
            "Canonical final exposure is unbounded or dispatch is not stopped"
        )
    with ledger._db() as db:
        uncertain = list(
            db.execute(
                "SELECT member,reserved,charge FROM calls WHERE settled=0"
            )
        )
    if scenario in {"normal", "uncertain", "readiness"} and uncertain:
        raise RunRefused("This scenario requires confirmed model settlement")
    policies = {m.name: m for m in spec.members}
    if len(uncertain) != snapshot["unsettled_calls"] or any(
        row["reserved"] != policies[row["member"]].max_call_micro_usd
        or row["charge"] != row["reserved"]
        for row in uncertain
    ):
        raise RunRefused("Interrupted exposure was altered or refunded")
    return snapshot


def finish_controller(
    ledger, private: Path, scenario: str, *, now: float | None = None
) -> None:
    """Keep the deadline witness alive until the independent guardian observes it."""
    snapshot = ledger.snapshot()
    now = time.monotonic() if now is None else now
    if scenario == "deadline" and now >= snapshot["work_monotonic_deadline"]:
        remaining = snapshot["cleanup_monotonic_deadline"] - now
        if remaining <= 0:
            raise RunRefused("Original guardian cleanup deadline expired")
        wait_for(
            lambda: (private / "guardian-cleanup.json").is_file(),
            min(30, remaining),
        )
    else:
        ledger.cancel()


def controller(root: Path, prepared: Path, scenario: str) -> None:
    """Run one new fixture controller; the independent guardian owns stopping."""
    trial = CoordinationTrial(root / "private" / "trial")
    owner = None
    try:
        owner = LinuxNativeController(trial, prepared, scenario)
        owner.run(readiness_only=scenario == "readiness")
    finally:
        if owner is not None:
            finish_controller(owner.budget.ledger, owner.private, scenario)
        trial.stack.close()


def rehearse(root: Path, prepared: Path, scenario: str) -> dict:
    """Observe an exact controller and verify its guardian's terminal receipt."""
    import subprocess

    from taskvalet.swarm_host.manager import HostRuns

    if sys.platform != "linux" or os.geteuid() != 0:
        raise RunRefused("Linux administrator rehearsal only")
    if (
        root.parent.parent != Path("/var/lib")
        or not root.parent.name.startswith("task004-native-five-")
        or root.exists()
    ):
        raise RunRefused("Use a new explicitly disposable scenario directory")
    root.mkdir(mode=0o755)
    private = root / "private"
    private.mkdir(mode=0o700)
    with (private / "controller.log").open("xb") as output:
        child = subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-B",
                "-m",
                "tests.model_relay.linux_native",
                "controller",
                str(root),
                str(prepared),
                scenario,
            ],
            env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=output,
            start_new_session=True,
        )
        try:
            if scenario in {"controller-loss", "cancel"}:
                wait_for(
                    lambda: (private / "holding.json").exists()
                    or child.poll() is not None,
                    90,
                )
                if child.poll() is not None:
                    raise RunRefused(
                        "Controller exited before its held native unit"
                    )
                holding = json.loads((private / "holding.json").read_bytes())
                active_ledger = HostRuns(
                    private / "trial" / "canonical-host", clock=host_clock
                ).open(root.name)
                active = LinuxHost(active_ledger).properties(holding["unit"])
                if (
                    active.get("ActiveState") != "active"
                    or int(active.get("MainPID", "0")) <= 0
                ):
                    raise RunRefused(
                        "Fault requires an actually running native process"
                    )
                if scenario == "controller-loss":
                    child.kill()
                else:
                    HostRuns(
                        private / "trial" / "canonical-host", clock=host_clock
                    ).open(root.name).cancel()
                save(
                    private / "injection.json",
                    {"kind": scenario, "confirmed": True},
                )
            child.wait(timeout=330)
            if scenario in {"normal", "readiness"} and child.returncode:
                raise RunRefused(
                    "Native workflow failed; preserve its private controller log"
                )
            if (
                scenario not in {"normal", "readiness"}
                and child.returncode == 0
            ):
                raise RunRefused(
                    "Failure rehearsal unexpectedly completed normally"
                )
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=5)
    receipt = wait_for(
        lambda: (
            (private / "guardian-cleanup.json").read_bytes()
            if (private / "guardian-cleanup.json").is_file()
            else None
        ),
        30,
    )
    cleanup = json.loads(receipt)
    ledger = HostRuns(
        private / "trial" / "canonical-host", clock=host_clock
    ).open(root.name)
    linux = LinuxHost(ledger)
    units = Inventory(ledger).resources("unit")
    if scenario != "readiness" and not any(
        "-native-" in unit["id"] for unit in units
    ):
        raise RunRefused("Rehearsal never reached native worker dispatch")
    if not cleanup["complete"]:
        raise RunRefused("Independent native cleanup remains incomplete")
    # The guardian excludes only itself while cleaning; now verify its own exit too.
    for unit in units:

        def stopped(unit=unit):
            state = linux.properties(unit["id"])
            return state.get("LoadState") == "not-found" or (
                state.get("ActiveState") in {"inactive", "failed"}
                and state.get("MainPID") == "0"
            )

        wait_for(stopped, 5)
    snapshot = check_accounting(ledger, scenario)

    def evidence(name):
        path = private / name
        return json.loads(path.read_bytes()) if path.is_file() else None

    validate_fault(
        scenario,
        cleanup,
        snapshot,
        holding=evidence("holding.json"),
        injection=evidence("injection.json"),
        uncertain=evidence("uncertain-fence.json"),
    )
    report = {
        "scenario": scenario,
        "controller_exit": child.returncode,
        "cleanup": cleanup,
        "ledger": snapshot,
        "units": len(units),
        "model_spend_micro_usd": 0,
        "production_qualified": False,
        "launch_allowed": False,
        "compute_scope": "synthetic local Taskvalet checker reports; no real Glitnir worker-exit proof",
    }
    if scenario == "readiness":
        if snapshot["calls"] != 0:
            raise RunRefused("Readiness changed model accounting")
        report["readiness"] = json.loads(
            (private / "readiness.json").read_bytes()
        )
    if scenario == "normal":
        report["workflow"] = json.loads(
            (private / "workflow.json").read_bytes()
        )
    save(root / "result.json", report)
    return report


def main() -> None:
    """Require explicit test paths and a finite named synthetic scenario."""
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("controller", "run"))
    parser.add_argument("root", type=Path)
    parser.add_argument("prepared", type=Path)
    parser.add_argument(
        "scenario",
        choices=(
            "readiness",
            "normal",
            "cancel",
            "controller-loss",
            "uncertain",
            "deadline",
        ),
    )
    args = parser.parse_args()
    if args.kind == "controller":
        controller(args.root, args.prepared, args.scenario)
    else:
        report = rehearse(args.root, args.prepared, args.scenario)
        print(
            json.dumps(
                {
                    "scenario": args.scenario,
                    "units": report["units"],
                    "cleanup": report["cleanup"]["complete"],
                    "model_spend_micro_usd": 0,
                }
            )
        )


if __name__ == "__main__":
    main()
