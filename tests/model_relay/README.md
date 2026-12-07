# Task004 offline model-relay fixtures

Current installed-host observations, exact historical pins, reusable test evidence
and remaining remote-lifecycle limits are recorded in
[the shared-runner support index](../../docs/design/004-shared-runner-lifecycle.md#saved-installed-host-observation-and-consolidation).
The dated sections below retain their original incremental scope; they are not
blanket current qualification statements.

This directory contains pure protocol fixtures, Hugin transport unit tests and
explicitly opt-in native runtime tests. Relay tests start local fake listeners;
only the opt-in native tests execute real Hugin/Codex model/tool loops. All model replies,
tool data, IDs and usage are synthetic; no paid provider is reachable.
The reference contract remains a test oracle, not a production relay, ledger or
complete native API validator.

The suite fixes a provisional profile: four-byte unsigned big-endian payload
length; at most 2,000,000 UTF-8 JSON bytes per frame; at most 24 nesting levels;
256 events; and 8,000,000 aggregate encoded response bytes. These limits are
fixture constants, not automatically admitted RunSpec defaults. Future production
readers must enforce limits incrementally before allocation, including timeouts,
instead of reading an unbounded stream and calling this bytes-only oracle.

The fixtures cover open/accepted/event/terminal/error envelopes, complete nested
tool schemas and call IDs across two request turns, reasoning item preservation,
version/authority-field refusal, malformed/truncated/extra/oversized input,
duplicate keys, invalid Unicode, nonfinite numbers, stream gaps/reordering,
foreign attempts, terminal ordering, retained uncertain usage and safe errors.
The example dialects carry `/fixture-v1` intentionally: no native CLI or provider
has been claimed to emit or accept these examples.

Fixture definitions live in conftest.py. The pure contract/verdict tests need
only pytest and never start a process or listener:

    PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest       tests/model_relay/test_contract.py       tests/model_relay/test_cli_configuration.py       tests/model_relay/test_native_verdicts.py       --confcutdir=tests/model_relay -q

That command covers 64 pure cases. Hugin unit/native tests additionally require
the project and its SDK/runtime dependencies. Native tests require explicit
TASK004_NATIVE_TRANSPORT=1; the Codex test also requires the exact pinned macOS
binary and permission to install its child sandbox. Without opt-in, both native
tests skip before their fake-provider fixture starts.

See [native results and commands](../../docs/design/004-native-model-transport.md).
The conftest boundary keeps the standalone suite independent of root fixture
imports; normal project tests still collect these files. This does not replace
the repository-wide checks.

## Pinned CLI configuration result

The [isolated configuration evidence](../../docs/design/task004-evidence/codex-isolated-configuration.json)
records a passing configuration-load check against the exact pinned Codex CLI.
The [earlier metadata record](../../docs/design/task004-evidence/codex-compatibility.json)
retains the original blocked probe as history. This result supersedes only its
configuration-validation blocker, not the native-runtime qualification gates.

A fresh temporary working directory, minimal explicit environment, disconnected
stdin and closed extra descriptors are used. macOS Seatbelt makes personal home
trees (including the Data-volume alias), root's home and system keychains appear
absent through ENOENT denials. Network access, file writes, helper fork/exec and
securityd lookup are denied. HOME and CODEX_HOME are neither assigned nor changed.
The CLI uses only inline synthetic settings and a fake gateway token. Its installed
bundle is read-only to the child, with its SHA256 checked before every case and
after the matrix. The checker exits without starting an app-server or agent.

The valid managed configuration passes: Responses wire, loopback base URL,
gateway-token environment name, provider auth disabled, request/stream retries
zero, WebSocket capability false, search disabled, read-only sandbox selection,
never-request approvals and analytics disabled. Nine negative controls are rejected
for their exact field/diagnostic: invalid wire, retry type/count, WebSocket type,
unknown root/provider controls, search mode, missing provider and auth type.

Seven sampled controls pass: synthetic personal-tree and alias reads return
ENOENT, file writes are denied, loopback connection and bind attempts are denied,
helpers are denied, and the environment has only explicitly supplied keys plus
known Apple/Python locale metadata. The control probe permits its own sole
interpreter instead of the CLI; it is not a trace of every CLI syscall.

This is a personal-path-masked filesystem view, **not a chroot or a complete
filesystem/IPC allowlist**. Three trials with broader read allowlists aborted
before configuration validation; that approach was stopped. A byte-only relocation
of the executable also did not yield configuration JSON, so the qualified
configuration check uses the installed bundle without assuming it is relocatable.
Neither trial supports any compatibility claim.

Reproduce only the configuration check on this Mac, using Python 3.12+:

```sh
python tests/model_relay/check_cli_configuration.py   --evidence-directory /Users/erikarne/gimle/hugin-task004-planning
```

The evidence directory must be under /Users so a newly created synthetic canary
can test that personal-tree access is denied. The checker needs permission to
install its child Seatbelt policy from the parent environment. It does not use
administrator privileges, personal credentials or a model API. Temporary inputs
and canaries are removed after the check. The report contains commands, policy,
binary/script hashes, exact outputs and explicit limitations.

**Configuration-load validation passes; managed execution remains NO-GO.**
Acceptance does not establish effective routing, retry behavior, native Responses
tool loops, packaged skill compatibility or Linux isolation. Those still require
separately scoped implementation and deterministic native-runtime qualification.

## Validation on 2026-11-15

- The original 44 protocol tests passed on Python 3.12.16 with pytest 9.1.1; the initial 39 also passed
  on Python 3.15.2. Two added semantic cases failed before their reference checks
  were implemented, then passed: a pre-send error after native output and an
  unallocated error falsely carrying an attempt ID. A third red/green regression
  from panel review requires retained exposure to identify its allocated attempt;
  a positive pre-send retained case is also covered.
- Available cached black 26.10.1, isort 9.0.2 and flake8 7.5.0 were used for this
  directory. They are not the repository-pinned hook versions.
- Repository `uv --offline run pre-commit run --all-files` and
  `uv --offline run pytest -x -q` could not start because required packages were
  uncached (`virtualenv==20.35.4` and `pyarrow==22.0.0` respectively). No packages were
  downloaded. Therefore no commit or full-suite success is claimed.

Replay/admission nonce durability, guarded live-claim admission, provider charging,
HTTP/SSE encoders, socket isolation, guardian cleanup and native-engine conformance
remain future implementation/integration tests owned by the relevant runtime and
Taskvalet components. This suite neither simulates nor authorizes those effects.


The configuration checker adds nine failing-then-passing verdict regressions:
an unrelated config-load failure must never count as evidence that a particular
invalid setting was rejected. The final standalone suite has **53 passing tests**.
Three panel roles reviewed correctness, security and acceptance/reproducibility.
Their one deduplicated P2 was the broad negative-case verdict; it was corrected
and independently verified. No remaining significant findings were reported.


## Native transport follow-up (2026-11-16)

The opt-in native tests now pass on the actual Hugin Session/SDK and pinned Codex
CLI. Each performs three fake model requests and two tool calls: a missing-fixture
error, a successful fixture result, then a final completion. Hugin uses a
session-scoped dependency; managed restores require explicit rebinding. Codex
preserves namespaced MCP declarations/results and uses a separate, empty state
directory through the documented per-child CODEX_HOME setting. The task-specific
path variable is runtime_codex_directory; the host environment is not modified.

Strict feedback checks require actual dialect-specific tool-result records,
correct call IDs, unique association and exact fixture payloads. Codex completion
requires an assistant agent_message followed by turn.completed, not an incidental
marker in output. Eleven pure regressions cover missing/misassociated/duplicate
feedback and false completion.

The current fixture suite has 70 passing cases (69 in the loopback-confined
Hugin/pure run plus the separate exact-port-confined Codex run). An additional
82 existing session, call-budget, router, model-adapter/schema and Taskvalet
binding regressions pass. The project-pinned dependency environment/full hooks
remain unavailable offline, so no full-suite success or commit is claimed.


## Shared-budget relay follow-up (2026-11-16)

Both native test paths now pass through the actual Taskvalet MeteredRelay,
RunLedger and HostRuns with one simulated cap and distinct fixture capabilities.
The closed fixed-charge synthetic contract is unchanged; all real model spend is
zero. Native JSON/SSE is preserved through a versioned opaque adapter envelope,
not flattened into a language prompt.

The current suite has 113 passing cases: 108 under the outer localhost policy and
5 native-Codex-parent cases under their own child policies. The latter now includes
test_shared_native.py, so exclude both that file and test_codex_transport.py from
the outer sandbox command. The optional local Taskvalet companion and cached Lark
parser are required for accounting integration tests; an absent companion skips
those modules while a broken installed dependency remains an error.

See [shared-budget results and exact commands](../../docs/design/004-shared-budget-relay.md).
The tests cover reserve-before-send, one shared cap across runtimes, races, usage,
truncated/incomplete streams, replay, conflicting settlement, lost replies,
counter/deadline preservation and pre-admission policy-byte drift.
# Private Unix follow-up

The latest slice adds the reusable private Unix client and a fixture host, and
runs the same native Hugin/Codex cases over HTTP and Unix. The complete offline
suite now passes 143 tests. See
[private transport scope and invocation](../../docs/design/004-private-unix-relay.md).
The earlier per-slice results below remain historical. All charges are simulated;
actual spend is zero. Locked full-project checks remain blocked offline.

The later [locked project qualification](../../docs/design/task004-evidence/project-checks.json)
supersedes that dependency blocker: 1,992 project tests pass with 63 capability or
opt-in skips, and all 143 relay cases pass against the locked SDKs. The native
tests use only the deterministic fake. See the private Unix design for the macOS
offline test environment and remaining production gates.

## Native Taskvalet coordination

`test_coordination.py` joins both real native engines to Task044's guarded tools
and isolated APIs. The five-member, two-team scenario publishes attributed
synthetic checked evidence, fetches and carries peer source/provenance, records
independent review and synthesis, and unlocks only the selected follow-up while
preserving the owner queue. Hugin runs its actual Session/SDK in the trusted test
host; Codex uses a restricted child and host-owned CodingAgentBridge service.
Native credentials and journals stay in the fixture host. Closing model requests
after Review are refused before reservation, and the final ledger is sealed.

The suite now has 161 cases, including 18 coordination cases. Run the latter
with the same explicit native opt-in and pinned CLI requirements:

```sh
TASK004_NATIVE_TRANSPORT=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest \
  tests/model_relay/test_coordination.py --confcutdir=tests/model_relay -q
```

The native tests must run from a parent allowed to install the child policy;
macOS rejects nested policies. Runtime imports can come from non-editable wheels:
copy this test package outside both checkouts, install the pinned runtimes and
dependencies, and run there. The digest pins actually imported runtime modules.
The Taskvalet companion's private `_Fixture` is used as version-pinned test
scaffolding, not promoted to a supported public application API.

See [native coordination scope and results](../../docs/design/004-native-coordination.md)
for the CLI schema projection, controlled stop behavior, installed-dependency
snapshot boundary and remaining production gates. These are prescribed model
responses and synthetic checker reports; no real provider or Lean kernel runs.

## Managed preparation, admission and cleanup

`test_managed_coordination.py` runs the same native workflow through the generic
Taskvalet host lifecycle and `MemberBroker`. It tests inert preparation, artifact
and claim drift, persistent tool/job limits, exact receipt replay, uncertain
recovery and owned resource/job cleanup. It requires the companion from
Taskvalet main `34dec728`; the narrower production notebook profile is unchanged.

```sh
TASK004_NATIVE_TRANSPORT=1 TMPDIR=/private/tmp PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 \
  python -m pytest tests/model_relay/test_managed_coordination.py \
  --confcutdir=tests/model_relay -q
```

The managed resource backend is explicitly a local fixture. Unknown handles or
failed teardown remain incomplete; no process adoption or automatic restart is
implemented. Linux isolation, independent guardian recovery and live worker-exit
receipts remain outside this qualification. See the managed-control section of
the native coordination design for the exact boundary.

## Mixed Linux qualification preparation

`test_qualification_package.py` connects the existing fixture `RunSpec` to the
new Taskvalet-owned mixed-host candidate contract. It needs the candidate
companion wheel; an older companion skips this module. Tests check preservation
of original bindings, limits and prepared ledger clocks, explicit missing Linux
artifacts, and refusal to overwrite a previously prepared package. Passing
preparation never grants launch authority or qualifies Linux behavior.

Optional `TASK004_HUGIN_WHEEL` and `TASK004_TASKVALET_WHEEL` paths use actual local
wheels for this fixture; absent paths use clearly inert unit-test bytes. No wheel
is installed or executed by the compiler. See
[the mixed-host preparation plan](../../docs/design/004-mixed-host-preparation.md)
for the native HTTP/AF_UNIX policy gap, proposed topology and twelve pending
real-host cases.

## Linux native rehearsal fixture

`linux_native.py` composes the existing Taskvalet host ledger, member broker,
unit inventory, Linux launcher and independent guardian around five native
members. `linux_native_relay.py` runs fixed fake providers in an independent
private-network service using that same ledger. The operator supplies pinned
root bindings and an isolated installed interpreter; preparation grants no
production admission.

The `readiness` scenario checks all five member preparations, then stops before
native runtime dispatch and requires zero ledger calls. The remaining scenarios
check the normal evidence/review/selection path and named stops. Kernel probes test the actual worker namespace, private-file/socket
visibility and credential/tool discovery. Fault evidence must prove the intended
injection, rather than treating an unrelated startup failure as a passing case.
Interrupted provider calls retain their full original reservation. Deadline
controllers remain alive until the independent guardian observes the cutoff.

Diagnostic output includes only fixed exception types, code locations and numeric
status/ownership metadata. Exception messages, arguments, frame locals, URLs and
capabilities are omitted. Every scenario has a fresh synthetic authority namespace;
live actors and assignments are untouched. Checker results are synthetic and
provide no real Lean or Glitnir worker-exit evidence. The installed results below cover the five-participant workflow and named
faults; reports keep launch and production qualification false.

The installed Linux normal workflow and its cancellation, controller-loss,
settled-response-loss and native-work deadline cases have passed with zero model
spend. The deadline case declares its cutoff before admission and repeats
read-only knowledge requests on the exact claim; an earlier startup-only cutoff
is retained as a failed case. See the latest installed conformance results in
[the preparation plan](../../docs/design/004-mixed-host-preparation.md). Real
Glitnir worker-exit and remote profile qualification remain separate gates.
# Controller namespace preparation (Task004)

The managed host creates the private relay mountpoint before starting its
controller. A shared Linux controller accepts that directory only when it is a
private, canonical, empty directory. Standalone trials retain exclusive creation;
existing contents never authorize a restart. Namespace bootstrap testing and
validation timing run without providers before preparing another rehearsal.

## Shared fixture worker registration recovery

The shared-controller attachment now restores each verified, idle participant
registration through the existing Taskvalet API. Reconstructing the fixture service
also reconstructs its process-local worker registry; authentication and an active
claim alone do not authorize a research publication. Registration restores the same
worker identity after validating the original claim. It does not enroll
an actor, issue a credential, change queue ranks or start another host lifetime.
Pending journal writes remain a refusal requiring separate reconciliation.
The pending check and registration are serialized under the journal lock; this
path never invokes automatic replay, including when a write appears after the
initial assignment check.

Regression coverage reproduces the lost-registry publication HTTP 403 and the
subsequent Review HTTP 409. It then verifies publication, all five Review
handoffs, selection and cross-team reuse after attachment. The first producer is
also tested through a real Hugin Session with deterministic completions: four
synthetic calls reach Review with no further call. These are isolated protocol
checks, with no paid provider or formal proof-verification claim.

## Independent cancellation receipt handoff

The zero-job cancellation regression uses the actual shared guardian, canonical
cleanup and execution-bound receipt reader, with only kernel signalling and unit
observations simulated. The supervisor leaves the guardian alive until it saves
the independent cleanup receipt and driver result. Only then can it stop the
guardian and confirm terminal cleanup. Missing or invalid receipts retain
uncertainty even when every unit has exited; polling never renews the original
cutoff. This offline regression does not qualify the remote five-scenario run.

## Separate local TLS API

`test_tls_transport.py` runs the actual runner and participant tool/worker APIs
against a separate Uvicorn process with a private test CA and fresh synthetic
SQLite stores. The explicit `TASK004_NATIVE_TRANSPORT=1` opt-in also drives all
five pinned native clients with fake providers over that TLS boundary. Default
in-process tests remain unchanged. The API child and its request/evidence sizes
are bounded; teardown stops only its retained process handle.

`test_tls_cleanup.py` restores an original member journal in a separate canceller
process after controller exit, preserves unrelated jobs, and refuses missing or
unreachable job evidence. It does not claim Linux service cleanup. Archive
restoration has a pinned v2 TLS variant; host namespace routing and explicit API
watchdog ownership are still prerequisites to another host package. No test here spends model
budget, deploys a service or launches a live campaign.

## Private archive TLS continuation

`test_archive_tls.py` preserves original participant run IDs, credentials,
assignments, claims and ledger lifetime through the private v2 attachment. It
completes the scripted five-member handoff against the independent TLS API and
synthetic worker, without starting another API process. The v1 in-process archive
continues through its existing tests.

The same tests exercise `shared_guardian` with simulated kernel stops and actual
TLS job cancellation. They check controller-stop ordering, unrelated-job
preservation, unchanged pending journals, transport startup refusal and cleanup
uncertainty for missing/changed trust or unavailable API. Original cutoff checks
include reopening pinned clients. This is local software integration evidence;
existing Linux namespace/socket restrictions remain unchanged and still require
a separately prepared pinned API route before a host package can be ready.

## Private Unix control route and administrative completion

`test_private_api_route.py` uses a fixed-target opaque byte forwarder: TLS still
terminates at the original private-CA API. Controller/guardian clients use real
HTTP transport over Unix sockets, without an IP connect route. Archive restore
pins socket inode, owner metadata, original run scope, CA and origin. Nothing
starts a replacement API or changes the native service catalog/network policy.

The independent supervisor owns API and forwarder child handles, absolute
startup deadlines, scope acknowledgement and terminal receipts. Three explicit
administrative process records supplement the thirteen native slots. Work
cleanup and coordinator terminal reporting precede administrative shutdown;
combined completion also checks child exits, socket removal and the saved work
receipt. Parent loss, deadline expiry and API/forwarder failure are bounded and
cannot mint successful work or a replacement lease. Stale supervision fences the
same original run. The separate mutable-heartbeat tests reproduce publication
interleavings and retain private-file and deadline checks.

The opt-in native test exercises five actual Hugin/Codex clients with fake
providers and verifies the coding-agent sandbox cannot connect to the control
socket. Other tests cover restored tool flows, pending/lost responses and the
shared guardian with simulated kernel stops. This is local composition evidence;
installed Linux mount/network namespaces, service ownership and host cleanup
remain separate qualification gates. No model budget is spent.
