# Task004 worker exit, recovery and remote qualification

This increment adds installed Linux tests and their portable regressions. The
normal, cancellation and lost-exit worker cases passed in isolated delegated
services. Independent recovery exposed a shared shutdown-budget bug. After its
reviewed correction, all four installed emergency-stop cases passed. These
results grant no launch authority and do not change the qualified notebook
profile or the previously saved five-member results.

## Real worker exit

The fixture calls the unmodified split-package Glitnir `Worker.run_once`. Its
client uses loopback HTTP and the real authenticated Taskvalet API, with fresh
isolated credentials and storage. No synthetic checker completion or replacement
worker method supplies the exit result. An authenticated heartbeat for the exact
original job gates insertion of a trusted test descendant into that job's actual
cgroup. The descendant starts a separate session, ignores SIGTERM and outlives its
leader. A separate control process stays outside the job subtree.

Success requires independent observation of `cgroup.events` reporting
`populated 0`, the escaped descendant's exit, and survival of the unrelated
control. The worker's sealed exit must retain the original worker, lease, job,
source and cgroup; the API must accept that exact receipt. The worker checker may
report unavailable when its pinned Lean toolchain is absent. That still exercises
worker exit, but establishes no proof success or supported checker/toolchain pair.

The bridge authenticates the native heartbeat before invoking the test hook. It
reuses the existing eight-connection bounded server, with two-second idle and
five-second absolute request cutoffs. Malformed-input diagnostics retain fixed
error classes rather than request bodies or capabilities.

The normal and cancellation cases test real subtree cleanup. The lost-exit case
drops one reply after the server commits the actual receipt, then invokes the
original `retry-exit` CLI against the saved journal. Replay must preserve the
complete original job record. A separate copied journal omits the receipt to
verify that `recover-exit` refuses same-boot reconstruction even when the group
is empty; the original sealed evidence is retained.

## Independent emergency recovery

The recovery fixture reuses the original Taskvalet host registry, ledger,
inventory, Linux launcher, independent guardian and sealed cleanup path. It
starts the guardian first and records real owned units, including a detached
member descendant and a separate unrelated control process. It injects only
failures in fresh private test state:

| Case | Required observation |
| --- | --- |
| SQLite write lock | External dispatch fence and exact unit stops despite unavailable accounting |
| Corrupt ledger copy | Original damaged bytes preserved, sealed-inventory stops, expected accounting teardown failure recorded |
| Torn sealed inventory | Valid known resources stopped; invalid inventory keeps the result incomplete |
| Clock-read fault | Corrupt a private boot-ID copy bound only into the guardian namespace; leave the real kernel clock untouched |

Every emergency case must report `resources_stopped: true` while retaining
`complete: false` and unreconciled accounting. Kernel cleanup alone cannot turn
unknown usage or a corrupt journal into reconciled success. All remaining
teardown callbacks run even when the deliberately damaged ledger cannot cancel;
unexpected database failures still propagate. Resume tests retain the original
run ID, reserved exposure and work/cleanup deadlines, and fence uncertain work.

## Prepared remote qualification

Preparation references Task048's existing `SSHConfig`/`SSHBinding` transport and
runner/session/execution/profile journals. Host, runner or mapping drift is
refused; there is no second-host fallback or replacement execution store. The
preparation manifest retains every case from Taskvalet's shared twelve-case
mixed-host matrix and marks each `not_qualified`.

An operator-approved exact host mapping and a supported mixed-agent profile are
still required. The current prepared Lean-worker backend does not establish a
five-member Hugin/coding-agent hosting profile. Installed runtime/root, skill,
preset, provider, original-lifetime, independent cleanup and artifact-retention
pins must be verified through that shared lifecycle before remote admission.
Real reboot/power-loss and unknown-lease recovery need their own evidence;
portable clock tests and an unrelated host reboot cannot stand in for them.

No production deployment, cloud allocation, real model invocation or campaign is
part of this preparation. The remote manifest always reports
`qualification_ready: false`, `launch_allowed: false` and
`production_qualified: false`.

## Installed results and correction (2026-12-04)

All three real-worker cases passed with the unmodified pinned split worker and
authenticated API. They independently observed an empty job cgroup, termination
of the session-escaped descendant, survival of unrelated work, acceptance of the
original worker/lease receipt, idempotent sealed replay and refusal to invent a
missing receipt on the same boot. The lost-exit case dropped one response after
commit. Normal and lost-exit checker results were unavailable; no proof success
is claimed. Cancellation remained cancelled. All three test services exited.

The first ledger-lock recovery case correctly rejected an incomplete result.
Its member used the same two-second maximum graceful stop as the generic host
profile, while the host's blocking stop operation could spend its entire
remaining two-second budget waiting. Its timeout handler then had no time for
SIGKILL or final verification. The guardian reported a member timeout rather
than falsely declaring all resources stopped. Every exact owned unit was later
confirmed to have zero main/control PIDs, and the failed receipt is preserved.

The shared Taskvalet shutdown correction reserves part of the one original
cutoff for force-kill and fresh exact-owner/PID observations. It also reconciles
command refusals when a unit has finished asynchronously, accepting only a fresh
confirmed stopped state. It changes no configured grace period or execution
lifetime. Four targeted regression cases and the existing shutdown/recovery
checks pass, including failure when a live unit remains unconfirmed at cutoff.
The correction was installed side by side in the isolated test runtime;
production is unchanged. All four corrected kernel cases passed:

| Case | Resources stopped | Accounting reconciled | Overall cleanup complete |
| --- | --- | --- | --- |
| Ledger lock | Yes | No | No |
| Damaged ledger | Yes | No | No |
| Torn inventory | Yes | No | No |
| Clock-read fault | Yes | No | No |

Each case stopped all three owned services and the detached descendant while
the unrelated control survived. The guardian fenced dispatch and retained its
original specification and work/cleanup deadlines. Corrupt ledger bytes and
the original backup were preserved; the torn inventory remained invalid. The
clock fault affected only the guardian's private boot-ID copy. The actual host
boot ID was unchanged. These are passing emergency-stop tests, not evidence of
reconciled accounting or complete recovery.

A final independent read-only check confirmed all 23 exact test units stopped
with zero main/control PIDs. It also verified 324 original artifact and installed
package files against their pinned hashes. No additional verifier code was
transferred to the host.

Validation passed 2,088 Hugin tests (68 skipped), 1,823 Taskvalet tests (38
skipped), 53 cross-project compatibility tests (one skipped), and 12 focused
tests against the installed correction wheel. Repository hooks passed. The
reviewed source and correction are committed on local feature branches; this
increment does not publish or deploy them.

The original bundle, original test runtime and failed evidence are retained.
No model spend, cloud allocation, production deployment or live campaign occurred.
The remote qualification manifest remains NO-GO, with all shared cases explicitly
unqualified until the actual remote mixed-agent profile supplies its own evidence.
