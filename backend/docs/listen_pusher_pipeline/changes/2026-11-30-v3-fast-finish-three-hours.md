# 2026-11-30: the fast first transcript covers a Finish of up to about three hours

- **Before.** A manual Finish of more than nine five-minute chunks (about 44.6 minutes) was refused
  as `too_long` before any spend and waited for the batch pipeline, so its notes took minutes
  instead of seconds. Production saw 91 such refusals in about 860 passes over seven days.
- **Now.** A long pass (over 20 minutes of audio) keeps twelve chunks in flight instead of three
  and is capped at 36 chunks (three rounds, about 2 h 58 min). Up to about 59 minutes is one round.
  A longer recording still returns `too_long` before any spend.
- **Pool.** `fast_finish_chunk` has sixteen workers instead of six, so a long pass's twelve always
  leave four (one whole short round) for short Finishes. Pass slots are unchanged: two short, one long.
- **Memory.** At most 20 chunk buffers per process (about 192 MB) instead of 11, plus one per pool
  worker for a request a stopped pass left running. `backend-integration` instances have 4 GiB.
- **Spend.** Unchanged controls: `CONVERSATIONS_V3_FAST_FINISH_LONG_PERCENT` and
  `CONVERSATIONS_V3_FAST_FINISH_LONG_DAILY_SECONDS`. At the observed volume (about 13 refusals a day)
  this adds roughly 15 to 25 audio hours of prerecorded transcription a day.
- **Unchanged.** The 45 s deadline, one retry per chunk, privacy at every dispatch, the provisional
  write that batch later replaces, and the short path.
- **Rollback.** Revert this change, or `CONVERSATIONS_V3_FAST_FINISH_LONG_PERCENT=0` to stop every
  long pass at once.
