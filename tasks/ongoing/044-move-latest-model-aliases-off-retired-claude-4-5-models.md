---
title: Move latest model aliases off retired Claude 4.5 models
state: ongoing
priority: high
labels:
- models
created: '2026-12-10'
created_by: agent/2546d52e-6de5-441e-97a8-dc5cd40cf01c
claimed_by: agent/2546d52e-6de5-441e-97a8-dc5cd40cf01c
claimed_at: '2026-12-10T21:14:44.369874+00:00'
branch: task/044_move_latest_model_aliases_off_retired_claude_4_5_models_80cfc048a8
console_approvals:
  6d22e5091fc3b6fa294d8080:
    request_id: 5c5b5d32-3d4e-4c36-8b1a-df6738927478
    operation: claim
    task: 044-move-latest-model-aliases-off-retired-claude-4-5-models
    executed_by: agent/2546d52e-6de5-441e-97a8-dc5cd40cf01c
    source: Console
    verification: agent_relay
    approval: 'Owner said in the console: "Yes, fix Hugin" (the registry and client
      fix for the retired claude-sonnet-4-5 alias), "Allow approved claim" when asked
      how task 044 should be claimed, and "Done, retry claim" after enabling console
      actions.'
    previous_claim: null
    expires_at: '2026-12-10T21:24:42.732841Z'
    observed_revision: f1b3d0ce7bd19d81c00cfef41def5d4d7e1aa0db36adb18ddbd47a6d6486d36d:92eacaad998526ff53d94be010c2976ab12145f7
    question_id: null
review_requested: true
pull_request: https://github.com/arnovich/gimle-hugin/pull/162
---

## Context

Anthropic retired claude-sonnet-4-5 on 2026-11-30. Requests using the sonnet-latest alias now fail with not_found_error (seen 2026-12-06 from the hugin API key on Causa). The registry maps sonnet-latest to claude-sonnet-4-5. AnthropicModel defaults to temperature=0 and forced tool_choice any, which Claude Sonnet 5.5 rejects with HTTP 400, so changing the alias alone is not enough.

## Outcome

- [ ] sonnet-latest resolves to claude-sonnet-5-5 and agents run on it: the registry has a claude-sonnet-5-5 entry without a temperature, AnthropicModel sends tool_choice auto (keeping disable_parallel_tool_use) to models that reject forced tool use and handles turns without a tool call, haiku-latest and opus-latest are reviewed, and tests cover the new behavior.

## Plan

1. Point `sonnet-latest` at `claude-sonnet-5-5` and `opus-latest` at `claude-opus-5-5`, and register both IDs explicitly. Claude Opus 4.5 retires on 2027-01-22, so `opus-latest` would break next. `haiku-latest` stays on `claude-haiku-4-5`, which is still served.
2. Configure the new entries without `temperature` (they reject non-default sampling), with `tool_choice` `auto` plus `disable_parallel_tool_use` (they reject forced tool use), and with `max_tokens` 16000, because adaptive thinking now counts toward the limit.
3. In `AnthropicModel`, when `tool_choice` is `auto` and tools are offered, retry a reply that has no tool call, up to `tool_call_retries` (default 2). Each retry appends a user reminder naming the tools, which keeps the history append-only. This mirrors the Ollama adapter's strict tool calling. Token usage counts every attempt. Once the retries run out, the text is returned, as before.
4. Read reply text from the text blocks instead of `content[0]`, so a leading thinking block can't hide the reply.
5. Add tests in `tests/test_current_claude_models.py`, then run the full suite, the linters and a panel review.

## Conversation

### note · agent/2546d52e-6de5-441e-97a8-dc5cd40cf01c · 2026-12-10T21:14:44Z

Owner approval relayed by agent (Console). Operation claim; request 5c5b5d32-3d4e-4c36-8b1a-df6738927478; previous claimant none.

Owner said in the console: "Yes, fix Hugin" (the registry and client fix for the retired claude-sonnet-4-5 alias), "Allow approved claim" when asked how task 044 should be claimed, and "Done, retry claim" after enabling console actions.

### note · agent/2546d52e-6de5-441e-97a8-dc5cd40cf01c · 2026-12-10T21:35:49Z

PR 162 is ready for review. Sonnet/Opus latest now point at the 5.5 models, with tool_choice auto plus retry, and incomplete replies raise. The full suite passes except 4 agent-builder tests that fail because the macOS temp path is a symlink. Not yet verified against the live API: run one real tool loop on sonnet-latest before deploying.

### note · agent/2546d52e-6de5-441e-97a8-dc5cd40cf01c · 2026-12-10T21:48:10Z

Live check on sonnet-latest (claude-sonnet-5-5) passed. The tool_chaining pipeline ran 4 model calls with tool results in history and finished as a success. hello_world finished in 2 calls. One text-only reply was retried and then called the finish tool. No 400s.

### note · agent/2546d52e-6de5-441e-97a8-dc5cd40cf01c · 2026-12-10T22:05:41Z

Owner said in the console "merge it when ready". PR 162 merged as 189db74 after CI passed. The task stays in Review until the owner accepts it. Causa still needs a Hugin redeploy.
