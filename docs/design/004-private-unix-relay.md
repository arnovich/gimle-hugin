# Task004: private Unix relay transport

Offline implementation and validation, 2026-11-16. Extends the native transport
and shared-budget integration. No deployment, live experiment, real provider
credential or actual model spend occurred.

## Implemented path

The reusable client and strict frame codec live in
`src/gimle/hugin/integrations/unix_transport.py`. They have no Taskvalet, SDK,
provider-discovery or accounting dependency. The offline host and compatibility
frontends live in `tests/model_relay/unix_relay.py` and exercise the client with
the actual Taskvalet MeteredRelay, RunLedger and HostRuns already used by the
previous slice. Taskvalet source remains unchanged.

```mermaid
flowchart LR
  H[Native Hugin Session and SDK] --> HF[Hugin HTTP frontend]
  C[Pinned Codex and MCP] --> CF[Codex HTTP frontend]
  HF -->|private AF_UNIX| U[Host relay adapter]
  CF -->|private AF_UNIX| U
  U --> R[Taskvalet MeteredRelay]
  R --> L[One canonical RunLedger]
  R --> F[Local deterministic fake provider]
```

The host core has **no HTTP listener** on this path. Each member frontend knows
only its own Unix capability and has a separate native HTTP token. The native
child receives that HTTP token, never the host Unix capability, ledger or
upstream URL. Its existing macOS policy allows outbound network access only to
its own frontend port. Native Chat Completions JSON and Responses SSE remain
intact. No prompt flattening or alternate model route was added.

## Protocol and ownership

The version is `task004.private-native-unix/v1`. Each frame is a four-byte
big-endian length followed by one strict UTF-8 JSON object, limited to 2 MB and
24 levels of nesting. Empty, truncated, duplicate-key, nonfinite and non-object
frames are refused. Reads use an absolute deadline, which slow byte delivery
cannot extend. The client never retries an uncertain exchange.

The only request shape contains the exact protocol version, run/package scope,
server incarnation, member, request ID, member capability and native body. The
host checks its kernel-reported peer UID, scope and capability before invoking
the existing core admission checks. There are no client-controlled reserve,
settle, reset, provider URL, price or ledger-administration operations.

Each host owns a fresh short socket path under a 0700 directory; the socket is
0600. The client checks directory/socket type, owner, modes and observed inode
identity, and verifies the kernel-reported server UID. Peer checks use
`getpeereid` on macOS and `SO_PEERCRED` on Linux, failing closed elsewhere.
Teardown removes only the matching owned endpoint; a replacement is left alone.
The short temporary root is portable, but this execution evidence is macOS only.

This assumes **trusted same-UID host processes**. An inode check before connect
does not authenticate against a malicious same-UID replacement racing that
check. Incarnation scope prevents accidental stale-host admission, rather than
providing cryptographic server authentication. Untrusted native processes must
remain excluded from host sockets and capabilities by the isolation layer.

The host buffers the complete native result until terminal usage validation and
ledger settlement. It then sends a scope-bound result and waits for a final
delivery acknowledgement. The frontend acknowledges only after its HTTP write
and flush succeed. This confirms local delivery, not consumption by the native
client. Failed or missing acknowledgement fences future dispatch and preserves
the known charge. Missing provider usage retains the full original reservation.
Reopening the same ledger or starting another socket host cannot reset either.

Both listeners cap active handlers at eight. Socket I/O has bounded deadlines;
HTTP connection deadlines start before request-line/header parsing. Shutdown
interrupts owned accepted sockets before joining handlers and reaps frontend
deadline timers. This is owned-process cleanup, not an independent guardian.

## Validation

The existing native test cases run against both HTTP and Unix paths. On Unix:

| Case | Observed result |
| --- | --- |
| Shared synthetic cap 40 | Hugin and Codex complete all six model requests, including typed tool error/recovery; exposure 30, no unsettled calls, six delivery acknowledgements |
| Shared synthetic cap 20 | Hugin completes three requests; Codex is refused before any upstream request or MCP tool call; exposure 15, run fenced |
| Hugin missing usage | One upstream request; full reservation 10 retained, run fenced |
| Codex truncated SSE | One upstream request; full reservation 10 retained, run fenced, no partial tool action |

All figures above are **simulated micro-USD**, using the unchanged synthetic
contract: reserve 10, settle a confirmed fake result at 5. Actual model spend is
zero. Native success also checks pre-dispatch exposures 10, 15, 20, 25, 30, 35.

Additional regressions cover framing bounds, slow frames, peer-check refusal,
wrong scope/capability, unknown versions/administrative fields, duplicate attempt
IDs, socket permissions, observed replacement, absent endpoints, uncertain
usage after host restart, failed local delivery, and cleanup with idle or partial
HTTP headers. Source pins include the Unix client and host adapter.

The complete relay suite passes **143 tests**, up from 113 in the previous
slice. This includes 30 additional cases: 11 codec tests, 15 private relay tests,
and four additional native cases from exercising both transports. See
[the evidence record](task004-evidence/private-unix-relay.json) and
[review synthesis](task004-evidence/review.md).

Run in the prepared private offline environment from a parent allowed to bind
local sockets and install the native children’s restrictive policies:

```sh
TASK004_NATIVE_TRANSPORT=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest \
  tests/model_relay --confcutdir=tests/model_relay -q
```

The native children install their own exact-port policies; macOS cannot nest
those under the previous outer policy. The parent fixture forwards only to its
fixed loopback fake, with no real key, proxy discovery or redirects.

Cached formatting/import/lint checks and whitespace checks pass. The required
locked project pre-commit and full pytest commands cannot start offline because
`pyarrow==22.0.0` is uncached. No commit or full-project pass is claimed.

## Remaining gates

This implements and exercises buffered private transport, not the complete
streaming v2 design or a production host service. Linux deployment/isolation,
independent guardian recovery, real-provider cost admission, durable raw usage
receipts and the complete locked dependency suite remain separate checks.
Task004 remains in progress; no Taskvalet publication or owner acceptance is
implied by these local tests.

## Locked dependency follow-up

The later [project qualification](task004-evidence/project-checks.json) supersedes
the dependency blocker above. The frozen project dependencies are installed:
the full project suite passes 1,992 tests with 63 capability/opt-in skips, and
the complete native relay suite passes all 143 cases using the locked SDKs.
No tests were disabled or assertions weakened.

The full suite runs with Internet access denied and a canonical temporary root.
Because macOS refuses its setuid `ps` inside Seatbelt, the test PATH contains a
disposable non-setuid, ad-hoc-signed copy for process metadata checks. The system
utility is unchanged. The native fixtures retain their own exact-port policies.
Typing and docstring fixes address the pinned hooks; secret-scan exceptions are
limited to reviewed public fingerprints and synthetic test inputs.

Historical source pins remain intact. This qualifies committing the offline
slice; Linux isolation, production supervision, pricing and live admission remain
open Task004 gates. Final hook results are recorded in the qualification file.
