# Short fragments beside a listed conversation stay hidden; late speech joins a card only across short pauses

Contract: [Recording-derived conversations v3](../../listen_pusher_pipeline.mdx#recording-derived-conversations-v3)
(the `CONVERSATIONS_V3_HOME_LIST_SHORT` paragraph).

## Why

Since `CONVERSATIONS_V3_HOME_LIST_SHORT` went on in prod (#27132, serving 2026-12-03 06:37Z), every finished short
conversation is listed. Most of them are fragments of a talk Home already shows. Measured on the owner account,
2026-12-01 to 2026-12-03, short cards listed on Home:

| Rule | Listed short | Beside a full card (clutter) | Alone, hidden (lost) |
|---|---|---|---|
| Off (before #27132) | 0 of 273 | 0 | 62 |
| On (#27132) | 273 of 273 | 211 | 0 |
| On, hidden when a full card is within 5 min (this change) | 62 of 273 | 0 | 0 |

A 10-minute reach loses 32 lone short talks; a 40-word floor on top of the 5-minute rule loses 47.

On the same morning one card started 30 minutes before its own speech. A late sync piece landed after
every card between it and that card had been published. The pass loaded only the recordings it plans, so the
two were one stretch (a 29 min 58 s pause, inside the 30-minute stretch gap), and `_absorb_unowned` gave the
piece to the next published card in the window however far away it was. The card then spanned nine other
cards.

## What changed

- `visibility.hide_short_beside(rows, existing)`: after a builder pass builds its rows, a listed short row
  (reason `below_word_minimum` or `uncertain_background_below_word_minimum`, not a manual end) is hidden when a
  listed full row (any other reason, not deleted or discarded) of this pass or of the loaded rows starts or ends
  within 5 minutes of it. The reason is unchanged, so it still owes no created delivery. The loader already reads
  every derived row within its margin (at least 20 minutes) of the speech it plans, so the rule reads nothing
  more.It acts only while `CONVERSATIONS_V3_HOME_LIST_SHORT` is on; no new switch.
- `planner._absorb_unowned` takes the window's lines: late speech reaches the published card after it only
  through pauses of at most `ABSORB_REACH` (5 minutes), line to line. Speech before a longer pause stays a card
  of its own.

## Limits

A short row is judged when a pass builds it. On the owner's three days, 201 of 211 short rows beside a full card
had that neighbour when they finished. The other 10 stay listed until a later pass rebuilds them.

## Rollout and rollback

Ships with the backend release, no new switch. Rollback: revert the PR (rows built after that are listed again;
rows hidden before stay hidden until rebuilt), or `CONVERSATIONS_V3_HOME_LIST_SHORT=off` to hide every short row. The absorb reach has no switch: rollback is a revert, or `CONVERSATIONS_V3_ABSORB_LATE_SPEECH=off`
for no absorption at all.

Check: share of finished automatic `v3_derived` rows listed with a word-minimum reason and a listed full row
within 5 minutes falls to near zero for rows finished after the deploy; listed short rows with no full row
within 5 minutes are unchanged.

## Tests

- `tests/unit/test_conversations_v3_short_beside.py`, `tests/unit/test_conversations_v3_late_speech_absorb.py`.
- Lab scenario `home_short_beside_conversation`: on main the fragment beside the full talk is listed; with this
  change it is hidden and the lone short capture stays listed. Same operation counts as main.
