# Unowned junk off Home, wrong-language and repeated titles

Owner feedback for December 14 to 20. Every rule is deterministic, reads the card's own words, and adds no outline
prompt change. Builder contract: [conversations v3](../conversations-v3.md).

## Unowned junk (`CONVERSATIONS_V3_UNRESOLVED_LOOP_GUARD`, default on)

These rules apply only when no segment is the wearer's, hand labelled or matched to a known person. A missing owner
alone never hides a card: speaker resolution often abstains on the wearer. A manual End and a user-curated card always
stay. The transcript is kept.

| `home_hidden_reason` | Rule |
| --- | --- |
| `recognizer_loop` | One voice by the final diarization pass, on a spaced-language card; a clause of 3+ words said 3+ times; repeated clauses hold 60% of the words (40% when the text has a run such as フフフフ). Never `zh`, `ja`, `ko`, `th`, `multi` or no language. |
| `transit_announcement` | 3+ different announcement phrases, in sentences holding half of the words. Riders talking over announcements hold the majority, so their card stays. |
| `uncertain_background_below_word_minimum` | Unowned background clips under 60 seconds stay hidden below the configured word minimum even when short cards are listed. |

The existing non-owner loop rules missed the reported card because its speaker was unresolved, its copies were not
consecutive and it lasted six minutes, under the ten of the hollow-envelope rule.

## Titles (`CONVERSATIONS_V3_RETITLE_LANG_MISMATCH`, default on)

- **Wrong language.** A locked title that names a language the card is not in, and shares no topic with the notes, is
  replaced by the title the notes propose when the notes support it. This now also works on a late rewrite. New
  speech on such a card owes a rewrite, inside `late_absorb.MAX_REWRITES`.
- **Repeats.** The builder sets `v3_title_repeats` on a card still owed its first notes when a visible card within 20
  minutes has the same title. Its first notes may then replace the title. Of two cards in one pass, the earlier keeps it.

A user title or curated card never changes. `CONVERSATIONS_V3_NOTES_RETITLE=off` turns both off too.

## Backfilled memories

A memory extracted from a conversation more than 3 days old (7 until Dec 24) now stores `valid_from` (API `valid_at`) as the
conversation's start. `created_at` stays the storage time: list order, cursors and the 48-hour short-term expiry read
it. `conversation_id` was already kept on every conversation-derived memory; X and app imports have none by design.

## Rollback

Set a switch to `off` on the services that run the builder and notes. The next pass applies the old rule; titles
already corrected stay. The memory change has no switch.
