# Task004 mixed SSH profile preparation

Taskvalet now supplies a shared mixed SSH preparation/verification contract.
Hugin's qualification helper consumes it rather than duplicating installed-root,
original-ledger or host/session/execution validation. Its optional profile pin
retains the exact five-member RunSpec, native preparation, original deadlines and
shared SSH/runner/session/execution references.

`prepare_bound_remote` delegates fresh verification to Taskvalet before preparing
the remote matrix. `prepare_remote` can also describe a profile already inspected
by the caller, but always requires its independently retained digest and never
claims installation, authentication or approval from that descriptor alone.
Neither helper contacts a remote host or starts services.

All twelve shared remote cases remain `not_qualified`, along with explicit
reboot/power-loss and unknown-lease gates. The approved SSH binding remains null;
readiness, launch and production qualification remain false. Prior worker-exit,
emergency-stop and native Linux component evidence stays distinct from complete
remote mixed-host qualification.

This completes the profile preparation slice, not the mixed hosting backend.
The shared runner still needs a versioned mixed catalog, authenticated attachment
to the original execution/session, exact inventoried native-pair dispatch, and
status/cancellation/recovery/artifact reporting. Those must be implemented and
rehearsed offline before remote qualification. Static catalog pins must remain
separate from per-execution bindings to avoid circular runner-config hashes.

No deployment, model spend or live campaign is part of this preparation.
