# v3 builder: outlines keyed by what was said, and a first-open counter

Two changes. The first is on by default with a kill switch. The second is measurement only.

## `OMI_V3_OUTLINE_POLICY` (default `key`)

Before this change `service._reconcile_outlines` found a stretch's stored outline by a key over the whole
prompt: the lines, the account background (profile, bound people, the day's earlier titles) and the preceding
conversation. A changed title earlier in the day, or a profile edit, sent unchanged lines to the model again.
A pass that was not partial also dropped the stored outline of every stretch it did not load.

| Value | Behaviour |
| --- | --- |
| `key` (default; unknown values too) | `service._outlines_by_lines`: an outline is stored and found by `context.lines_key` only, the stretch's messages (including its pinned language rule) and the preceding conversation's title and line. The account background is out of the key and is read only for a model call. Stored outlines of stretches a pass did not visit are kept (`outline.with_unvisited`). |
| `key_np` | `key`, with the preceding conversation also left out of the key. It stays in the prompt. Opt-in: in the lab this arm carried stale subjects into later titles, so it waits for a title-staleness check. |
| `off` | The kill switch: the earlier path, unchanged, including experiments `outline_keep_stored` and `outline_context_on_demand` and the unpinned-language rekey. It is deleted under SCA-6906 once `key` has served cleanly for one release. |

What does not change under `key`: when a stretch is asked about (`outline_ready` or an open), the prompt of a
call, the timing-preview reuse for an unlocked stretch, the retry of failed outlines, and planning. A model
call under `key` sends the same messages as before.

What can change for a user: a stretch whose lines and preceding conversation are unchanged keeps the outline
it has, where the earlier path asked again and could get a different title or cut. Home titles and cuts
therefore differ from `off` only where `off` would have replaced an outline of the same lines.

Stored rows gain `lines_key`, equal to their fingerprint. Rows written by the earlier path lack it, so after
deploy each stretch that is loaded again is asked once more; the same holds after a switch to `off` and back.
A backfill (`derive`) pass keeps no unvisited rows, as before.

Lab, 7 replay days (omi-workspace `data/run-2026-12-10-outline-policy-lab/README.md`): `key` made 11% fewer
outline calls (21% in the live-like mode) with cuts and titles inside the run-to-run noise. A third arm, a
growth rule for open stretches, made the same calls as `key` and was dropped.

Watch after deploy: `omi_conversations_v3_model_calls_total{kind="outline"}` per
`omi_conversations_v3_summary_writes_total`, the Home media/background leak counters (R-20261026-02) and the
title-lag guard. Under `key` a pass keeps the outlines it did not visit, so a heavy owner's builder lease
document grows toward the 128-row / 256 KiB cache bound and is re-encrypted and written on every builder pass.
For the 2026-12-18 readout, compare the outline-call savings with the Firestore write volume. Use
`omi_conversations_v3_reconcile_billed_writes` for confirmed writes per builder pass chain, including lease
writes, and `omi_firestore_billed_writes_by_origin_total{origin="http:/v1/conversations-v3/reconcile"}` for
writes attributed to the reconcile endpoint. Cache payload size requires a separate measurement.
Roll back with `OMI_V3_OUTLINE_POLICY=off`.

## `omi_conversations_v3_first_opens_total{age}`

An explicit open is `GET /v1/conversations/{id}` (not `status_poll=1`) or
`GET /v1/conversations/{id}/summary/stream` sent with `X-Omi-Recording-Detail: 1`. The first one for a
`v3_derived` conversation counts once, by the time from the conversation's end to the open: `lt1h`, `1to24h`,
`1to7d`, `gt7d`.

- No Firestore read or write, and no new field. The conversation document is not touched: a write to it would
  change its revision and make a builder or on-open pass in flight discard its commit as `source_changed`.
- First is decided by one Redis `SET v3:first_open:{uid}:{conversation_id} NX EX 2592000` per explicit open,
  through the bounded request client, on the database pool (`first_open.note` queues it; the request does not
  wait). Both routes of one open ask; only the one that sets the key counts.
- The key lives 30 days, so a conversation opened again after that counts again.
- When Redis is unavailable nothing is counted and the error is logged by type.
- The age uses the time `note` was called, not when the pool ran the write.
