# Surgical v3 cohesion, the R-20261026-02 gate, quality guards and admitted-only daily synthesis

One PR (#27552), five default-on switches, each a kill switch that restores main's behaviour on the next pass
or consumer call. Nothing is migrated or backfilled, audio and transcripts are never changed, and `discarded`
is never set.

## What changed

- **Outline cohesion** (`CONVERSATIONS_V3_SURGICAL_COHESION`). The v3 outline keeps one continuous wear
  stretch as one conversation: changes of topic, people or activity become sections. Room TV, video, podcast,
  game or broadcast audio is classified as media and non-owner room talk as background. Outline clock times use
  the owner's stored time zone (UTC when none is stored; a failed read or an invalid zone name is counted through
  `record_fallback`, `capture_timezone` -> `utc`). Sit-down chapters of one stretch join across people inside the
  2 h cap, and a shrunk finished card is judged on its own words.
- **Settle older by default** (`CONVERSATIONS_V3_SETTLE_OLDER_DEFAULT`). Every owner gets the #26771
  older-stretch settlement: an offline WAL drain extends the open stretch instead of minting a card per file.
  Off restores the `CONVERSATIONS_V3_SETTLE_OLDER_OWNERS` allowlist. `CONVERSATIONS_V3_SETTLE_ON_LANDING=off`
  still turns all of it off.
- **R-20261026-02 gate** (`CONVERSATIONS_R20261026_02_V3_GATE`). One predicate,
  `utils/conversations/admission.excluded_by_r20261026_02`: a card with `home_hidden` true, kind
  media/background/bystander/noise or content kind media/noise never reaches memories, action items, short
  tasks, on-open summary eligibility, L1 memory admission, open loops or the daily summary and recap. It holds
  whatever `MEDIA_NOISE_MODE` or `EPISODE_COMPOSER_REUSE` says. User authority (kept, user title, photos,
  manually labelled owner speech) still admits the card. A day whose every card is gated declines the recap
  (`not_generated`) instead of storing an empty one.
- **Quality guards** (`CONVERSATIONS_V3_QUALITY_GUARDS`):
  - No memories or action items from a card whose every segment is positively not the owner. Unknown owner
    attribution still extracts.
  - The memory prompt omits unclear attribution instead of falling back to "discussed".
  - Non-owner repeat loops (three or more copies of a clause of three or more words, any script) collapse on
    the v3 card after diarization. Transcript admission drops an ASCII loop only on a segment positively
    identified as not the owner: sync marks every segment `is_user` false before diarization, so an
    unresolved segment can be the owner's own speech.
  - A finished automatic card that is a hollow envelope (10 min or more, under 50 words) or carries an
    explicit placeholder title (anchored match, such as "Unclear speech fragments") under 60 words is hidden
    from Home at write time. A legacy card this rule hid shows again on its next automatic write once it no
    longer qualifies, for example after a WAL append brings real speech. A user-curated card (photos, a user
    title, a star, kept or restored, manually labelled owner speech) is never hidden by this rule, and one it hid
    earlier shows again once it gains that authority. Other rules' hides are left alone.
- **Daily synthesis** (`CONVERSATIONS_DAILY_SYNTHESIS_V2`). One call on the existing `daily_summary` model
  reads admitted episodes only: no clock anomalies over 4 h, and voice work as titles only. Over 80 episodes,
  the newest are kept in time order. The owner's resolved name, when known, is a system line so owner facts and
  named third parties stay apart (the unnamed-account placeholder adds no line). Reply episodes with ids the request never sent are dropped. An unusable
  reply, any provider error (timeout, 5xx, rate limit) or nothing admitted falls back to the legacy generator in
  the same request. Logs carry the exception type only.

## Rollback

Set the switch to `off` on the backend runners. Each switch is read per call or per pass and needs no deploy.
Rows already hidden by the v3 planner stay hidden until their stretch is rebuilt. Skipped derived rows are not
backfilled.

## Evidence

Unit tests: `tests/unit/test_conversations_surgical_daily_synthesis.py`, which covers every switch on and off,
plus the existing admission, media-consumer, recap and v3 suites. Pipeline Lab scenarios were rerun on the
branch.
