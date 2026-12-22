# Grouping shadow, containment detector and sync workers deleted (SCA-6184)

Three finished switches and their code are removed. Production already ran the surviving behaviour,
so serving does not change. STT contracts are untouched.

- `SPEAKER_GROUPING_SHADOW*` (ruling: R-20261128-01). Stored transcripts keep the predictions it
  wrote inside `speaker_grouping_internal`; storage still carries them until their 30-day expiry and
  client projections still remove them. `provider_speaker` provenance is unchanged.
- `CAPTURE_GROUP_CONTAINMENT_MODE` (same ruling). Capture groups form on shared speech alone
  ([contract](../conversation-lifecycle.md)).
- `OMI_BACKEND_SYNC_WORKERS`. `backend-sync` always execs one uvicorn process.
