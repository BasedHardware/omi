# Bound batch retries and paid conversation attempts

[Batch lease recovery](../../runbooks/backlog-state-machine.md) now retains an
exhausted job in quarantine by default. Setting `CAPTURE_RETRY_CAP_ENFORCED=false`
restores cohort behavior for future decisions. Existing holds keep their audio.

The gateway counts provider attempts, including streaming, Flex and fallback,
in Redis for six hours from the first call. The ceiling is six per owner and
outline start minute and first utterance, and 24 per owner and conversation digest across foreground
and background notes. Both outline prompt formats carry the local start minute.
An edit to that first utterance or start minute gets a new budget.
Older notes clients without a digest bypass the cap. Redis errors permit work.
Check `llm_gateway_conversation_cap_total` for allowed, denied and unavailable
decisions. Set `LLM_CONVERSATION_CAP_ENABLED=false` to disable enforcement.
A denied outline returns empty content and `finish_reason=conversation_cap`
in both transports so builders commit the fallback. A denied summary returns
HTTP 400 with `param=conversation_cap`. Background processing returns failed
to the lease owner for fenced settlement instead of raising a task 500. The
existing foreground stream error and bounded recovery rules still apply.
The digest travels only on the internal gateway request. No text enters Redis.

Tests cover retained audio, rollback, edited outlines, cross-route notes,
streaming and non-streaming dispatch in `test_backlog_state_machine.py` and
`test_llm_gateway_openai_compatible.py`.
