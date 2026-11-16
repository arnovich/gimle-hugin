# Task004: native runtimes through the shared-budget relay

Offline validation, 2026-11-16. Extends the
[native transport fixture](004-native-model-transport.md). No deployment, live
campaign, real provider key, Taskvalet task write or actual model spend occurs.

## Actual components and scope

Both native runtimes now use member-scoped HTTP endpoints backed by Taskvalet's
existing **MeteredRelay, RunLedger and HostRuns**. These are imported from the
local Taskvalet source, not replaced by fixture accounting. No Taskvalet source
was modified and no second ledger, claim store or scheduler was introduced.

```mermaid
flowchart LR
  H[Native Hugin / SDK] --> G[Member-scoped fixture gateway]
  C[Pinned Codex / MCP] --> G
  G --> R[Taskvalet MeteredRelay]
  R -->|reserve / settle / fence| L[One canonical RunLedger]
  R --> A[Native protocol adapter]
  A --> F[Local deterministic fake]
```

The accepted Taskvalet relay deliberately supports only its fixed synthetic cost
contract. This integration preserves that boundary. The adapter transports a
versioned opaque native JSON envelope through the existing relay's prompt/text
fields; it does not flatten conversation content into a language prompt. The
upstream receives native Chat Completions or Responses JSON with messages, schemas,
namespaces and tool-call IDs intact. An absent Responses output limit is explicitly
filled from the frozen member policy; supplied excess/boolean limits are refused.
The original request digest is included with the normalized body in the reserved
payload hash. No real provider model, URL or pricing contract is admitted.

This is a buffered synthetic integration adapter in tests/model_relay, not the
production Unix streaming protocol or Linux gateway from the reviewed design.
Responses SSE is validated and buffered until terminal usage is confirmed and
Taskvalet commits settlement. Native events are then delivered unchanged. No
partial tool call escapes a stream whose terminal usage is missing.

## Shared accounting

The synthetic members have distinct actor/assignment placeholders and capabilities,
one canonical host run ID and one budget. They do not claim to be live actors or
research assignments. Their existing live counterparts are untouched.

For this fixture, each request reserves **10 simulated micro-USD** and a valid
fixed-charge fake result settles **5 simulated micro-USD**. These are accounting
test values, not actual billing or token prices. Each member has three model calls,
128 output tokens, no compute jobs, a bounded request and original work/cleanup
deadlines. The RunSpec digest covers the limits; its package pin hashes the native
adapter/grammar, runtime source seams and the actual Taskvalet accounting sources.
Changed policy/package data is refused before gateway admission.

| Scenario | Durable result |
| --- | --- |
| Shared cap 40 | Both native loops finish: 6 calls, exposure 30, no unsettled calls; observed pre-dispatch exposures 10, 15, 20, 25, 30, 35 |
| Shared cap 20 | Hugin completes three calls; Codex is refused before upstream dispatch; 3 calls, exposure 15, run fenced |
| Concurrent reservations | Both reservations commit against one ledger before either upstream request; no per-runtime cap reset |
| Cap race | Second reservation is refused atomically; the already-reserved first attempt cannot dispatch after fencing |
| Missing/invalid usage or disconnect | Full reservation retained; same-ID recovery fences further dispatch and does not repeat the provider call |
| Truncated Responses stream | Reservation retained and no partial MCP tool action delivered |
| Incomplete result with valid usage | Confirmed fake charge settles; incompleteness is not silently treated as unknown or zero cost |
| Lost reply after settlement | Known charge stays settled; future dispatch is fenced; reopening does not refund or recreate a budget |
| Conflicting later settlement | Full reserved exposure is retained and the run stays fenced |

Native usage validation rejects absent reports, booleans, negative/noninteger
counts, inconsistent totals, unknown billing categories, excessive output and
invalid cache/reasoning subcounts. A completed response must match the admitted
synthetic model; Responses terminal identity must match its created response.
The SSE subset is parsed using a separate Lark grammar, checks event sequencing
and requires one final terminal record. Early usage-bearing deltas cannot settle.

Replayed IDs grant no new dispatch permission. Changed native bodies or members
under an existing ID are refused. Restart inspection uses the existing host root,
run ID, counters and original deadlines. Recovery cannot un-fence unknown effects.
There is no automatic provider retry, migration, new actor or new budget.

## Native isolation and test limitations

Both runtime children are restricted to their own relay endpoint, not the fake
upstream. Hugin uses its real Session/SDK/tool loop in a separate process, refuses
ambient credential/model discovery, and disables proxy discovery and retries.
Codex uses the pinned CLI, fresh private state and the prior fixture's scoped
read-only MCP setup. Native processes have bounded lifetimes and owned process
group cleanup. The parent host adapter only forwards to the fixed loopback fake,
with redirects/proxy discovery disabled and bounded responses/timeouts.

The HTTP frontend uses exact member/dialect routes, distinct capability checks,
bounded framing and sanitized refusal messages. It does not expose ledger methods
or accept model-supplied host paths, provider URLs, prices or authority overrides.
The Hugin child model is fixed to synthetic-only; the Codex child is likewise
prepared with that exact model and its member token.

These remain trusted local fixtures: complete filesystem/IPC isolation, argument-
bound helper execution, independent guardian recovery, real server claim admission,
durable raw usage receipts and live provider pricing are not qualified. Pending
usage lost before settlement remains reserved instead of being reconstructed or
guessed. Linux isolation and a complete locked production package still need their
separate acceptance checks. The native synthetic model retains its documented
fallback-catalog warning; no real-model quality/context claim is made.

## Running the offline checks

Install the local Taskvalet package into the private test environment without
downloads, alongside its cached parser dependencies. Taskvalet is an optional
test companion: budget modules skip if the package is absent, but do not hide
broken dependencies in an installed package. No Taskvalet server is started.

Run the non-Codex-parent fixture tests under the localhost-only policy, excluding
both files which install their own native child sandboxes:

```sh
sandbox-exec -p '(version 1) (allow default) (deny network*) (allow network-bind (local ip "localhost:*")) (allow network-inbound (local ip "localhost:*")) (allow network-outbound (remote ip "localhost:*"))' \
  env TASK004_NATIVE_TRANSPORT=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest \
  tests/model_relay --ignore=tests/model_relay/test_codex_transport.py \
  --ignore=tests/model_relay/test_shared_native.py --confcutdir=tests/model_relay -q
```

Run the native shared-ledger and standalone Codex files from a parent permitted to
install child policies; macOS does not support the nested outer/child combination:

```sh
TASK004_NATIVE_TRANSPORT=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest \
  tests/model_relay/test_shared_native.py tests/model_relay/test_codex_transport.py \
  --confcutdir=tests/model_relay -q
```

Result: 108 cases in the first group and 5 in the second pass. See the
[shared-relay evidence](task004-evidence/shared-budget-relay.json). Full project
checks remain subject to the previously recorded missing offline dependencies;
passing these fixtures does not accept Task004 or authorize a live launch.
