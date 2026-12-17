# Backend-sync worker bounds

The backend-sync two-worker profile preserves one sync diarization final pass per instance.
A worker that cannot immediately take the instance lock falls back to legacy speaker matching.
The fleet Redis reservation still applies to attempts that acquire the lock.

Each opted-in worker has eight Fast Finish chunk threads. A long pass can use four, leaving four
for a short pass on the same worker. A long recording requiring more than three rounds falls
back to batch before spending. The single-worker profile retains its existing limits.

[Pipeline contract](../../listen_pusher_pipeline.mdx) · [PR #26902](https://github.com/BasedHardware/omi/pull/26902)
