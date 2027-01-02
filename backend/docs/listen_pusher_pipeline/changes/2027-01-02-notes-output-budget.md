# Long conversation notes

The OpenAI `conv_structure` completion budget increases from 1,500 to 8,192 tokens.
The one-shot writer checks for a length stop before LangChain can close a partial JSON object.
If the SDK reports a length stop or notes still fail parsing after quote repair, synchronous
processing returns the [existing retryable 503](../conversations-v3.md) with `Retry-After: 2`
and records `notes_output`. This adds no provider call.

`CONVERSATION_PROCESSING_RETRYABLE_PROVIDER_FAILURE_ENABLED` defaults on. Turning it off
restores prior parsing and error handling. Revert the change to restore the old budget.
Regression coverage lives in `tests/unit/test_completion_token_cap.py`.
