# Task004 worker exit, recovery and remote qualification

This increment prepares additional installed Linux tests. Portable regressions
pass; the new kernel scenarios still require execution in an isolated delegated
service. They grant no launch authority and do not change the qualified notebook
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
