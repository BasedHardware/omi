# Short automatic conversations stay on Home (`CONVERSATIONS_V3_HOME_LIST_SHORT`, default off, on in prod)

Contract: [Recording-derived conversations v3](../../listen_pusher_pipeline.mdx#recording-derived-conversations-v3)
(the `CONVERSATIONS_V3_HOME_LIST_SHORT` paragraph).

## Why

A conversation is listed as the live row from its first stored words. When it ended by silence under the Home
word minimum (150 words, or 150 own words for uncertain background), the row was hidden at the lock, five
minutes after its last speech. On Home that reads as a conversation that was being recorded and then lost.

Prod, 6 hours to 2026-12-02 22:00Z, 20,569 automatic ends: 31.6% hidden as `below_word_minimum`, 22.6% as
`uncertain_background_below_word_minimum`, 10.2% as `media`; 35.4% stayed. A 35 s test capture was served by
`GET /v1/conversations/live` from 34 s after upload and by no route from 335 s. Of the hidden short rows read
over 3 hours, 97% (`below_word_minimum`) and 79% (uncertain background) already held a title and a line of
notes, and every one read on the owner's account held a title.

## What changed

- `visibility.project(..., list_short=)`: with the switch on, the two word-minimum outcomes return
  `home_hidden=False`. The reason is unchanged, so the row is still marked as under the minimum.
- `policy.created_eligible`: a row whose reason is one of the two (`word_floor.BELOW_MINIMUM_REASONS`) owes no
  conversation-created delivery, listed or not. Before, `home_hidden` alone kept it out.
- `config.conversations_v3.home_lists_short()` reads the switch; `planner.build` passes it.
- `database.conversations_v3_context.earlier_titles`: a row with one of the two reasons is left out of the
  day's titles in the outline prompt, listed or not. The prompt and its cache key stay what they were, so a
  listed short row causes no repeated outline call
  (`tests/integration/test_conversations_v3_outline_keep_stored_firestore.py`).

Media and recognized background stay hidden. No model call is added, because notes are decided by word count
and never by Home visibility (`process_conversation._get_structured`, `summary.summary_eligible`): a row
under 20 words is discarded as before, a row under 150 words keeps the short notes it already got, and an
uncertain-background row with 150 words in total but fewer than 150 of its own keeps the full notes it
already got while hidden. A listed row shows what it already held.

## Rollout and rollback

On for `backend`, `backend-sync`, `backend-sync-backfill`, `backend-integration` and
`backend-projection-pump` in `deploy/runtime_env/prod.overlay.yaml`. Rows hidden before the deploy stay hidden
until their stretch is rebuilt.

Rollback: set the five overlay entries to `value: 'off'`. Deleting them is not enough, Cloud Run keeps an
omitted env entry. With the switch off, rows finished afterwards are hidden again, and a row listed in
between is hidden again the next time its stretch is rebuilt (only `conversation` and
`wearer_recognition_uncertain` rows keep their visibility across a rebuild).

Check: share of finished automatic `v3_derived` rows with `home_hidden=true` and a word-minimum reason falls
to zero for rows finished after the deploy; `omi_conversations_v3_created_deliveries_total` per day does not rise.
