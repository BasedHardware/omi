# Longest unit first, and two speaker and silence shadows

Three switches, all `ops_kill`, default on. Only the first changes behavior.

## `SPEAKER_RESOLUTION_LONGEST_UNIT_FIRST`

`utils/conversations/batch_identity_evidence.py` opened a conversation's audio units in id (hash) order. When the
45 s limit stopped a long conversation, the unit holding most of its speech could be one that was never opened. Units
are now opened by the speech in their stored segments, longest first, with unit id breaking ties. Reference, privacy
and ownership checks still cover every unit first, in the old order. A run that opens every unit reads the same
evidence. The exception is units whose capture times overlap: the shared seconds are credited to whichever is opened
first, now the longer one. `false` restores id order.

## `OWNER_SELF_CONTENTION_SHADOW_ENABLED`

When arbitration leaves no owner because two voices both sound like the owner,
`omi_speaker_evidence_owner_self_contention_shadow_total{phase,outcome}` counts what accepting only the closest voice
(under 0.25, and at least 0.10 nearer than any other enrolled person) would have done. No label changes.
`phase="live"` counts every re-arbitration of a listen session, so read `finished`. One conversation can be
arbitrated more than once, so these are arbitrations, not conversations.

## `QUARANTINE_RECOVERY_SILENCE_GATE_SHADOW_ENABLED`

Just before quarantine recovery calls a recognizer,
`omi_batch_pipeline_quarantine_silence_shadow_total{outcome}` counts what a gate of strict CPU VAD under 1 s and worker
GPU VAD under 3 s would have done. A missing or unbound measurement is `missing_signal`, never silence. The call still
happens.

Tests: `test_batch_identity_time_limit.py`, `test_owner_contention_shadow.py`, `test_quarantine_silence_gate_shadow.py`.
