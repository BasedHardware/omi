# Diarizer gaps no longer hold batch speaker resolution at partial

## What changed

- `_resolve_original_batch` (`utils/conversations/speaker_resolution.py`) decides `resolved` versus
  `unavailable`, and the `resolver_exit` reason `resolved` versus `partial`, on coverage that leaves out
  unplaced `batch_abstention` rows. These are words no pyannote turn covers
  (`utils/conversations/final_pass_assignment.py`, `utils/batch_pipeline/projection_segments.py`). The pass
  never embeds them, so they could only ever count against the 90% bar.
- Above a third of the speech (`MAX_EXEMPT_SHARE`, `utils/stt/conversation_speakers.py`) gap rows count
  again, so a conversation that is mostly gaps stays partial.
- `owner_profile_compared` still needs raw coverage of 1.0. A conversation that resolves only because of this
  change never gets the owner receipt, so memory and action-item admission
  (`utils/conversations/admission.py`) and v3 card filtering (`utils/conversations/v3/quality_guards.py`) are
  unchanged for it.
- No label changes. Gap rows keep no speaker, stay `ambiguous` and keep their own speaker ids.
- `resolver_exit.coverage` stays the raw share. The playback-manifest resolver, sync-off resolution and the
  speaker-evidence record (`utils/speakers/evidence.py`, shadow only) keep raw coverage.

Contract: [resolved status](../../operational/batch-identity-evidence.md#resolved-status).

## Why

In a read-only sample of 54 partial or timed-out conversations, 38% of the uncovered speech on stored
partials was diarizer gaps, and a re-run cannot change that. A conversation that resolves gets "Speaker N"
labels, a speaker count and automatic names in the notes prompt. The late identity retry stops once it is
resolved and already has an owner label.

Re-running the same 54 without writes, the rule without a ceiling newly resolved 17. Gap speech was 10% to 31%
in twelve of them and 38% to 72% in the other five, with nothing in between. A third keeps the twelve.

## Rollout

No flag. Merge only after a public app build shows gap rows as plain "Speaker": the app numbers voices only on
a resolved conversation, and a released app gives every gap row its own number. Then it ships with the next
normal backend release. Rollback: revert. Done check over one serving day:
`resolver_exit` reason `resolved` share up on backend-sync with no change in `owner_profile_compared=true`
receipts or the personal-extraction block rate.
