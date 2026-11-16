# Task004 native model/tool transport validation

2026-11-16. This implements the next offline slice of the
[reviewed transport design](004-model-relay-transport.md), not a live campaign.

## Implemented behavior

Hugin Session now accepts an explicit completion dependency. AskOracle uses it
before any ambient model registry, credential loader or discovery path. Managed
sessions persist only a boolean requirement to rebind; the callable/SDK client is
not serialized. Restore and close fail closed rather than falling back to an
ambient provider. Ordinary sessions retain the default completion path. Managed
sessions suppress the unrelated ctrlrtn outcome request. OpenAIModel accepts an
explicit SDK client, and missing usage remains unknown instead of becoming zero.

The native fixture runs the real Hugin Session, AskOracle, OpenAI SDK, ToolCall
and ToolResult. The pinned Codex CLI runs its real Responses parser and stdio MCP
client. Neither loop is replaced with a manually stepped driver. Both make three
model requests and two tool calls: a deterministic error, successful recovery and
final completion. Tool schemas and call IDs are checked across the round trip.
Codex uses namespaced MCP function declarations/calls, as observed from the real
runtime; the original flat handwritten example alone could not establish this.

The Codex fixture explicitly opts into only its read-only fixture MCP tool with a
server-local auto policy and enabled-tools allowlist. Native JSONL must contain a
completed assistant result followed by a successful turn. Ordinary-message text,
wrong/duplicate call IDs and incidental completion markers are refused by pure
verdict regressions. These tools have no Taskvalet credentials or live authority.

## Isolation and bounds

The Hugin test process is Seatbelt-confined to localhost. Its SDK uses an explicit
fake URL/key, disables proxy discovery and retries, and refuses ambient credential
and model-registry entry points. The native Codex child is additionally confined
to the exact fake-provider port. Personal home/keychain paths are masked, stdin is
disconnected, extra descriptors are closed and its environment is explicitly built.

The native CLI needs writable state beyond configuration parsing. The fixture
uses a task-specific directory variable and the documented CODEX_HOME child-process
configuration for that directory's intended purpose. No host environment or HOME
is changed, and no personal config/auth file is copied. This differs from the
earlier config-only check, which required no runtime-state directory at all.

The allowed helper is the Apple Python executable. Seatbelt does **not** constrain
its arguments to one script: the trusted fixed fixture supplies those arguments.
This is an executable allowlist, not an argument-bound production tool sandbox.
General shell executables and external provider connections remain denied.

The fake accepts only its two model routes, a synthetic bearer token, bounded
request bodies and at most three requests per dialect. It has no forwarding
logic. The MCP fixture permits two known argument sets and records error/success.
The CLI has a 35-second parent deadline and its owned process group is killed and
reaped on exit. The fake listener is shut down and joined. Independent guardian,
power-loss recovery and descendant escape resistance are not qualified here.

## Pins and result limits

Codex CLI: 0.166.0-alpha.5.1; SHA256
`58a91f6ea19bea477ae3a2ec48d619f0039afe75d3476260747e11d201fa7cea`.
Bytes are checked before and after execution. The source worktree is based on
Hugin `cef8b1a6b8ca38ca6d7721daa4a695f4c392cd47`, with the reviewed local diff.
The editable test environment uses cached packages, including Python 3.12.16,
OpenAI 3.49.0 and httpx 0.28.1 (the SDK also installs httpx2 2.16.0). It is not
the project's complete locked production artifact. No packages were downloaded.

The synthetic model ID intentionally has no real catalog entry. Codex reports a
fallback-metadata warning; this validates transport, not a specific paid model's
context limits or behavior. A real model/catalog still needs explicit pinning.
Reported token usage is fake data, not spend. Actual model spend is zero.

No shared-price contract, server model-admission receipt, Unix streaming relay,
dispatcher or Linux namespace profile was deployed or qualified. The fixtures
test the native model-facing transports directly against a local fake. Tool
authority, canonical shared-budget enforcement and the reviewed host/gateway
integration remain separate implementation/qualification gates. Task004 is not
accepted or moved to Review by this result.

## Reproduction and validation

With the local offline test environment and native opt-in:

```sh
TASK004_NATIVE_TRANSPORT=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest \
  tests/model_relay/test_codex_transport.py --confcutdir=tests/model_relay -q
```

The Codex test installs its own child sandbox and must run from a parent allowed
to install it; macOS rejects nesting that policy under the outer Hugin sandbox.
Run the remaining fixture tests under the localhost-only outer policy:

```sh
sandbox-exec -p '(version 1) (allow default) (deny network*) (allow network-bind (local ip "localhost:*")) (allow network-inbound (local ip "localhost:*")) (allow network-outbound (remote ip "localhost:*"))' \
  env TASK004_NATIVE_TRANSPORT=1 PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest \
  tests/model_relay -k 'not native_codex' --confcutdir=tests/model_relay -q
```

Results: 69 fixture tests plus one separate native Codex test pass; 82 existing
regression tests pass. Cached black/isort/flake8 check the changed files. Full
project checks remain blocked by uncached pinned dependencies and must pass before
committing. See the saved [native evidence](task004-evidence/native-transport.json).
