## Retrying a transcript edit during account cleanup

When the ledger refuses an edit because a destructive operation holds the account gate,
`PATCH /v1/conversations/{conversation_id}/segments/text`
returns HTTP 409 with `{"detail":"account_gate_busy"}` and `Retry-After: 2`. The ledger checks the gate
before writing the correction, review entry or commit. Clients can retry the same segment replacement
after the delay. If the projected text already matches, the edit succeeds without another commit.

If the gate blocks transcript vector indexing after the edit commits, the route returns 200.
The server retries indexing after the response with eight delays totaling six minutes.
Each attempt checks account access and conversation visibility and reads the latest projection.
If the process stops or the gate outlasts the retries, replaying the same correction can also
rebuild the vectors without recording another edit.

SCA-9337 covers the former 500 response. The change uses the existing account gate and needs no flag.
The regression test in `tests/unit/test_conversation_segment_text_access_guard.py` checks refusal,
release and replay.
