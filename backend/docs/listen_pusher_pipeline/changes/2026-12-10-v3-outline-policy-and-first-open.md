# v3 builder: outlines keyed by what was said, and a first-open counter

Two changes. The first is on by default with a kill switch. The second is measurement only.

## `OMI_V3_OUTLINE_POLICY` (default `key`)

Before this change `service._reconcile_outlines` found a stretch's stored outline by a key over the whole
prompt: the lines, the account background (profile, bound people, the day's earlier titles) and the preceding
conversation. A changed title earlier in the day, or a profile edit, sent unchanged lines to the model again.
A pass that was not partial also dropped the stored outline of every stretch it did not load.

| Value | Behaviour |
| --- | --- |
| `key` (default; unknown values too) | `service._outlines_by_lines`: an outline is stored and found by `context.lines_key` only, the lines and the preceding conversation. The account background is out of the key and is read only for a model call. Stored outlines of stretches a pass did not visit are kept (`outline.with_unvisited`). |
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
title-lag guard. Roll back with `OMI_V3_OUTLINE_POLICY=off`.

## `omi_conversations_v3_first_opens_total{age}`

An explicit open is `GET /v1/conversations/{id}` (not `status_poll=1`) or
`GET /v1/conversations/{id}/summary/stream` sent with `X-Omi-Recording-Detail: 1`. The first one for a
`v3_derived` conversation writes `v3_first_opened_at` on the conversation document and counts once, by the
time since the conversation ended: `lt1h`, `1to24h`, `1to7d`, `gt7d`.

- The request does not wait for the write and does not fail with it (`first_open.note` queues it on the
  database pool; errors are logged by type).
- Both routes of one open load the row before either writes, so the write is a transaction that reads the one
  field and writes only when it is absent: one small read and at most one write per conversation, and nothing
  once the field is set.
- `idle_backlog.opened_at` is a different marker (the idle-backlog title claim) and is not reused.
- The field is not in the API response model.
