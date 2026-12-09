# Conversations v3 owner grounding and personal memory hygiene

Adds two default-on `ops_kill` switches for Conversations v3 quality:

- `CONVERSATIONS_V3_OWNER_PERSPECTIVE_GUARD` appends volatile speaker-grounding
  rules to v3 outline (`utils/conversations/v3/outline.py`) and notes
  (`utils/conversations/quality_levers.py`, `utils/conversations/quality_text.py`)
  without modifying cacheable prompt prefixes. Owner state is derived strictly
  from `utils/conversations/owner_attribution.py` (`primary_user` roles with
  positive provenance, never raw or carried `is_user` flags), and specific notes
  titles may replace generated placeholder/language-fragment outline titles
  without touching user-edited or `title_locked` titles.
- `CONVERSATIONS_V3_MEMORY_HYGIENE` filters personal memory candidates in
  `MemoryGate` (`utils/conversations/quality_levers.py`) during canonical
  extraction (`utils/conversations/process_conversation.py`): drops
  `third_party`-attributed candidates unless positively owner-sourced
  (`user_spoken`, `user_written`, or `"The User"`-prefixed), and suppresses exact
  structured `(subject_entity_id, predicate, arguments)` or unstructured
  `(subject_entity_id, normalized text)` duplicates against up to 200 recent
  visible canonical (`memory_items`) and legacy personal memories from other
  conversations.

Verified across 6-day real-gateway Pipeline Lab replays (`#27752`: ungrounded
second-person cards `-89%`, third-party memories `-100%`, placeholder titles
`-25%`, Home recall `12/12`), 56 affected Pipeline Lab scenarios, and unit
suites. Set either env var to `off` to revert on the next pass without a deploy.

[Pipeline contract](../../listen_pusher_pipeline.mdx)
