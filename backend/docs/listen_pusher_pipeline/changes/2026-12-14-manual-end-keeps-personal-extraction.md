# A manually finished voice note keeps its tasks when the voiceprint misses

A three-second voice note the person ended with Finish ("remind me to call an exterminator tomorrow at 9") could
lose its task. Voiceprint matching on a few seconds of speech often returns `no_match`. With a resolved owner
comparison and every segment `no_match`, `admission.owner_absence_conclusive` was true, so
`blocks_personal_extraction` removed the action items, short tasks and memories. The notes for the same card also
used third-person wording ("An exterminator was mentioned").

Changes:

- `admission.blocks_personal_extraction`: a short manual note (`admission.short_manual_self_note`: `manual_end is
  True`, one voice, no `not_user` label, fewer than `MIN_HOME_WORDS` words) skips the zero-owner guard. The guard
  still applies to automatic cards and to a long or multi-voice manual capture, such as a meeting the owner never
  spoke in. R-20261026-02 (`excluded_by_r20261026_02`) runs first and is unchanged, so a manual End on a media,
  background or hidden card is still kept out of the life graph.
- `quality_levers.notes_inputs`: the same short manual note gets the `OWNER_SELF_NOTE` grounding rule. The notes are written in second person and treat
  "remind me to …" as the owner's task. Every other card with no identified owner keeps the neutral rule.
- `v3.models.short_tasks` (automatic v3 cards with 20 to 149 words): the model now gets the capture's local start
  time and timezone, so it can resolve relative times ("tomorrow at 9"). The returned `due_at` values go through
  `normalize_action_item_due_dates`, which converts them to UTC as the full notes path does. Before this change the
  prompt had no reference date, and a naive `due_at` was stored as it came.

Rollback: revert this change. `CONVERSATIONS_V3_QUALITY_GUARDS=off` still turns off the whole zero-owner guard, and
`CONVERSATIONS_V3_OWNER_PERSPECTIVE_GUARD=off` still turns off the notes grounding rules.

Tests: `test_conversations_surgical_daily_synthesis.py` (a manual note keeps its tasks; automatic cards, long or
labelled manual captures and passive manual cards stay blocked), `test_conversations_v3_quality_levers.py` (self-note rule) and
`test_conversations_followups_and_voice_work.py` (`short_tasks` time anchor and UTC `due_at`).
