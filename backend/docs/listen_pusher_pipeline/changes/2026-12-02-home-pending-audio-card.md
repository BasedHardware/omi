# 2026-12-02: a Home row for audio that is not a conversation yet (flag `pending_audio_card`, default off)

## Problem

A capture has nothing on Home from the moment its audio reaches the server until its transcript is
merged. The recording row is never listed, and the conversation row is written by the builder only once
text lands. While the phone is listening the app draws its own capture row; when listening stops, or for
audio the phone uploads later, Home is empty until the queue has served that audio.

Automatic conversations of two minutes or more, ended 2026-12-03 01:20 to 03:00 UTC (1,344 rows): 60%
had a Home row within five minutes of their last speech. Of the rest, 24 points had their audio on the
server in time and no row (17 uploaded by sync and still queued, 7 sealed live recordings waiting for
their transcript), 8 points were uploaded late and 7 were still being recorded. A prod probe of the two
reads the app's Home makes (`GET /v1/conversations`, `GET /v1/conversations/live`) and of
`GET /v1/pending-work` returned nothing for an upload until its text landed.

## Change

With the rule on for an account, the first default Home page of the phone app starts with one unstored
row while the owner has waiting audio (`utils/conversations/v3/pending_audio.py`):

- **Source.** The owner's batch units that have no transcript yet (queued, leased or at the vendor),
  captured in the last 2 hours. A unit whose result is ready does not count: a silent result, or one
  the merge leaves aside, keeps `merge_pending` for hours (prod, 2026-12-03: 9 of 11 rows the first
  version would have shown were over such units, up to 2 hours old). One field-masked read, at most 160 rows, on the existing owner pending index
  (`database/batch_pipeline_store.recent_pending`). The index is earliest first, so a full page is
  followed from its last capture time, up to 3 reads; past that the card stands on the newest audio
  read. Both lanes put their units there: a sync upload at admission, a live recording at its seal.
- **Stretch.** Units less than 5 minutes apart (the builder's conversation gap) are one stretch. The
  newest stretch with at least 60 s of audio whose last unit ended at least 120 s ago is the card, from
  the moment its units are queued (the first version also waited 60 s after the upload; removed 2026-12-03). Audio that ended later may still be arriving, and the app
  draws its own capture row for it. Units held by the allowance, dead units and units parked by recovery
  are not waiting and do not count.
- **Not shown twice.** No card when one of the owner's conversations covers part of that time, or when
  an open conversation's last speech is within 5 minutes of it: the builder will add that audio to the
  conversation the app already shows. A hidden conversation counts, so audio filed as media or
  background gets no card. This is one bounded read of the owner's conversations that ended since the
  stretch began (`conversations_v3_live.recent_windows`, 1.5 s limit), made only when a stretch qualifies.
  A page whose read budget is already spent carries no card.
- **Row.** `status: processing`, `tile_state: transcribing`, empty title, the stretch's start and end,
  no transcript. The released app lists a processing row with a spinner and "Transcribing…" and titles
  it with its time. The id is one per owner (`uuid5` of the account), so the row stays the same row
  while units land and new ones arrive.
- **Read by id.** The app re-reads a processing row with `GET /v1/conversations/{id}`, keeps it while
  that read answers a processing row, and drops it on a 404. That route answers the card for its id from
  the same decision as the list, so the row leaves Home as soon as the list would no longer carry it.
- **Clients.** Only requests with `X-App-Platform: ios` or `android` get the row. Desktop, web and
  integrations read the list as before. Legacy (non-v3) Homes are unchanged.
- **Paging.** The row is added after the page headers are computed from the stored page, so the offset
  advance, cursor and has-more of the response are those of the page without it.

Nothing is stored, and the builder, the queue and the recording rows are not touched.

## What it does not do

- Audio still on the pendant or the phone has no card: the server does not know it exists. That needs
  an app release.
- Audio that lands with no speech makes the card disappear with no conversation in its place.
- A capture still being recorded is shown by the app's own capture row, as before.

## Cost

One read of at most 160 small rows per first default Home page from a phone on an admitted account,
plus the conversation read when a stretch qualifies. No model call, no write.

## Rollout and rollback

The contract paragraph is in `backend/docs/listen_pusher_pipeline.mdx` (search `pending_audio_card`).
Flag-store rule `pending_audio_card`, per account, default off:

    python scripts/omi_flags.py --project <project> set pending_audio_card --active --allow <uid> --reason "..."

then `--rollout` for a percentage. Watch `GET /v1/conversations` latency and 5xx,
`omi_fallback_total{from_mode="pending_audio_card"}` and the daily share of automatic conversations of
two minutes or more whose row was created within five minutes of `finished_at`. Rollback: deactivate the
rule. The app drops the row the next time it reads it.
