# M1 audit review and validation

Three independent panel-review roles reviewed the runtime audit on 2026-11-15:
runtime interoperability, security/shared budget, and acceptance/operations.

No blocking architectural finding was reported. Two P2 evidence corrections
were incorporated: preserve the exact probe sandbox policy/invocation and narrow
credential-read claims to the paths actually denied, without claiming a full
filesystem trace. The future cost inventory now explicitly includes cached and
reasoning tokens and provider-side tools. There were no conflicting verdicts.

Offline validation checked both JSON records, successful exit statuses, observed
versions, denial policies, invocation templates and document evidence links.
The inspected Task045 host/bridge sources have an empty diff against the stated
Taskvalet main commit. `git diff --check` passed for tracked changes; new files
were inspected separately as audit artifacts.

Repository-wide pre-commit could not start: `uv --offline run pre-commit run
--all-files` could not resolve uncached `pyarrow==22.0.0` in the new worktree.
Pytest has the same unresolved environment prerequisite and was not run. No
dependencies were downloaded. The audit is left uncommitted until required
repository checks can run; no runtime source changed.

Task004's claim receipt is preserved in the existing private planning directory.
Automatic approval review initially rejected an additional Taskvalet resume
request under the offline-only scope. The owner subsequently explicitly authorized
publication. M1 was published under the same writer and verified by exact readback:
note `b3f9e932f32aef4d4c6d5d65`, request
`045195f4-9418-483f-b145-5885afe45f23`. The task remains Ongoing and unqueued.
This M1 audit does not mark the full task's acceptance criteria complete.

## Model wire and transport design review

The same three-role panel reviewed `004-model-relay-transport.md`. Three P2
findings were incorporated and independently rechecked:

- Runtime interoperability: define a session-scoped managed completion dependency
  that bypasses Hugin's ambient registry, discovery and credential-loading paths.
- Security/shared budget: define guarded current-claim model admission, receipt
  expiry and post-admission release semantics rather than assuming existing tool
  guards already cover provider dispatch.
- Linux/operations: pin no automatic service restart, seal/stop on gateway loss,
  require a kernel bind restriction and test port takeover during the stop race.

The design also clarifies durable nonce-to-attempt mapping and terminal evidence
before reply delivery. All three reviewers reported no remaining significant
findings after correction. No disagreements remain. The verdict approves the
design as a basis for implementation, not as implemented or qualified isolation.

Local checks parse evidence JSON, verify Markdown links/fences/whitespace and
check exact M1 publication authorship/content. No new runtime or kernel tests
were run. Repository-wide checks retain the missing offline dependency blocker
above; the documentation remains uncommitted. No deployment or experiment occurred.

The separate model-wire/transport design remains local. Automatic approval review
rejected its publication because the owner explicitly authorized M1 publication,
not this additional design note. No publication command executed and no workaround
was attempted. Further design publication needs explicit authorization.

## Publication and offline fixture implementation

The owner subsequently explicitly authorized design publication. It was posted
and verified by exact content (terminal-newline normalization), same writer,
Ongoing state and unqueued rank: note `52e0e52e9cf8ef52b88f95d0`, request
`15049c6c-faa1-4803-bd11-0970f03cd71b`.

Offline implementation adds the standalone `tests/model_relay/` reference fixture
suite, not a production relay or native agent driver. Three panel roles reviewed
protocol correctness, malformed-input/fail-closed behavior, and acceptance/test
maintainability. Their findings deduplicated to one P2: retained exposure could
omit its attempt ID. A red/green regression fixed it, and a reviewer verified
closure with no remaining significant findings. All 44 tests pass on Python
3.12.16; available cached formatting/lint tools pass for this directory.

Pinned CLI metadata and static schema generation succeed, but no-server startup
configuration validation is blocked by the denied personal config path before
provider validation. Compatibility stays unverified/NO-GO. See
`codex-compatibility.json` for exact commands, policy, hashes and limitations.

Repository pre-commit and pytest commands still cannot start offline: pinned
`mypy==1.19.1` and `pyarrow==22.0.0` are uncached. No commit, repository-wide
pass, deployment or native runtime qualification is claimed.

## Isolated configuration validation

The owner authorized an offline config-only check without personal config or
credentials. The final checker and evidence are in
`tests/model_relay/check_cli_configuration.py` and
`codex-isolated-configuration.json`. Ten configuration cases (one positive,
nine field-specific negatives) and seven sampled isolation controls pass.
The pinned binary hash is unchanged, and temporary inputs/canaries are cleaned up.

The macOS filesystem view masks personal paths as absent and denies network,
writes and helpers. It does not provide a complete read/IPC allowlist or qualify
Linux. Trials with full read allowlists aborted, and an executable-only relocation
did not produce checker JSON; neither was used as successful evidence. No home
environment variables were reassigned and no personal credential was supplied.

The three-role panel reviewed correctness, security and acceptance/reproducibility.
One deduplicated P2 noted that generic configLoad failures could falsely satisfy
negative cases. Nine red/green regressions now require the exact field and expected
diagnostic. A reviewer verified closure; the offline suite has 53 passing tests.
Configuration-load compatibility is established for the pinned macOS binary;
effective native model transport and the Linux profile remain unqualified.
No Taskvalet publication, deployment or agent experiment occurred in this step.

## Native runtime follow-up (2026-11-16)

The real Hugin Session/SDK/tool loop and pinned Codex Responses/MCP loop both
pass deterministic error, recovery and completion. Hugin now has an explicit
session-scoped completion dependency, managed restore/close refusal, explicit SDK
client injection and unknown usage preservation. Native tests are opt-in.

Three review roles found two verdict weaknesses and stale scope/collection docs:
substring feedback could substitute for typed tool results, incidental output
could substitute for final completion, and ordinary test collection could start
native runtimes. Structured/dialect-aware checks, strict JSONL completion,
red/green regressions, explicit opt-in and updated documentation resolved those
findings. Correctness and acceptance reviewers independently verified the fixes.

Security review found no significant managed-transport defect. Its cautions are
retained: the helper policy constrains its executable, not its arguments, and
the native fixture uses the documented CODEX_HOME setting for isolated child
state. The task-specific directory variable is runtime_codex_directory; the host
environment is unchanged. This uses that tool setting for its intended purpose,
rather than repurposing it as a general workspace variable.

Results: 70 fixture cases and 82 existing regressions pass; cached formatting and
lint checks pass. Full project checks still cannot resolve pinned dependencies
offline (latest attempts: pandas==2.3.3 and pyarrow==22.0.0). No commit, deployment,
live campaign, real-provider call, model spend or full Task004 acceptance.
The host Unix relay, admission/cost contract and Linux profile remain gates.

## Shared-budget integration review (2026-11-16)

The next offline slice reuses the actual Taskvalet synthetic MeteredRelay,
RunLedger and HostRuns, without modifying Taskvalet source or adding accounting
storage. Native JSON/SSE is carried intact through a versioned fixture envelope;
SSE is buffered until validated terminal usage and settlement.

Accounting/protocol, security/recovery and acceptance/maintainability judges
reviewed the implementation. One P2 identified a missing transitive sandbox/pin
dependency in the prepared package digest. The policy source, expected CLI path
and binary SHA were added; a failing-then-passing drift regression and independent
review verify refusal before reservation/dispatch. No remaining significant
findings were reported.

Validation: 108 outer-localhost cases plus 5 separate native-child cases pass.
All charges are simulated and actual model spend is zero. Full project checks
still cannot start offline because mypy==1.19.1 and pyarrow==22.0.0 are uncached;
the work remains uncommitted. The source Taskvalet checkout stays unchanged.
No server publication, deployment, real model invocation or live campaign occurred.

## Private Unix transport review (2026-11-16)

Correctness, security and scope/maintainability judges independently reviewed
the private client, fixture host, member frontends and native integration.
Two deduplicated P2 findings concerned HTTP cleanup before headers complete and
a Mac-only temporary directory assumption. Both are corrected: bounded handlers
track and interrupt owned sockets, an absolute HTTP timer starts before parsing,
idle/incomplete-header cleanup regressions pass, and the short temporary root is
portable. All three reviewers independently verified closure.

Security review also required precise scope for observed inode replacement and
incarnation checks. The client and design explicitly assume trusted same-UID
host processes and do not claim race-proof server authentication. Native children
remain restricted to their own HTTP frontend rather than host Unix capabilities.
No remaining significant findings were reported within that documented scope.

The complete offline relay suite passes 143 tests, including both native engines
over the private socket. Cached formatter/import/lint checks pass. Locked project
checks remain blocked before execution by uncached pyarrow==22.0.0; the work stays
uncommitted. Actual model spend is zero, and no deployment, live experiment or
Taskvalet publication occurred.

## Locked dependency and commit-readiness review (2026-11-16)

The owner authorized installing the missing dependencies, running the full checks
and committing this reviewed offline slice. Frozen dependencies now resolve;
the full project suite passes 1,992 tests with 63 capability/opt-in skips. All
143 relay tests also pass with native opt-in and the locked SDK versions.
These results supersede the historical dependency blockers above.

The correctness, security and scope panel reviewed the final qualification fixes.
The Unix traversal annotation and packaging iterator return type preserve
behavior; existing cleanup-file changes are docstrings only, independently
checked by comparing executable ASTs. Public hash findings are individually
marked as non-secrets, and dummy credential exceptions stay on specific test
lines. Detector rules remain enabled; the scanner adds its normal baseline-file
self-exclusion and updates existing finding line numbers. No significant findings
remain. Final required-hook results are in project-checks.json.

The full suite retains Internet denial. Its macOS process-metadata helper is a
disposable unprivileged copy, not a system change. No model spend, deployment,
Taskvalet publication or live experiment occurred. Committing this slice does
not accept Task004 or qualify the remaining production gates.

All eight pinned hooks pass over all files: whitespace, final newlines, YAML,
isort, Black, flake8 with docstrings, strict mypy and secret scanning. The source
Taskvalet checkout and project dependency lock remain unchanged.
