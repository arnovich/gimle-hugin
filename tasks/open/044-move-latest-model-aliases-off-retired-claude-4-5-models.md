---
title: Move latest model aliases off retired Claude 4.5 models
state: open
priority: high
labels:
- models
created: '2026-12-10'
created_by: agent/2546d52e-6de5-441e-97a8-dc5cd40cf01c
---

## Context

Anthropic retired claude-sonnet-4-5 on 2026-11-30. Requests using the sonnet-latest alias now fail with not_found_error (seen 2026-12-06 from the hugin API key on Causa). The registry maps sonnet-latest to claude-sonnet-4-5. AnthropicModel defaults to temperature=0 and forced tool_choice any, which Claude Sonnet 5.5 rejects with HTTP 400, so changing the alias alone is not enough.

## Outcome

- [ ] sonnet-latest resolves to claude-sonnet-5-5 and agents run on it: the registry has a claude-sonnet-5-5 entry without a temperature, AnthropicModel sends tool_choice auto (keeping disable_parallel_tool_use) to models that reject forced tool use and handles turns without a tool call, haiku-latest and opus-latest are reviewed, and tests cover the new behavior.
