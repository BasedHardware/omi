# Gzip custody manifests (SCA-10533)

Each live audio pack is stored with a JSON manifest that holds one row and one
digest per packet. For Opus the manifest was larger than the audio. New
manifests can now be stored gzipped, which removes most of the bytes written.

- The writer compresses the JSON before encryption and names the encoding in
  object metadata (`manifest_encoding=gzip`). It does not set `Content-Encoding`.
- Digests, receipts, object paths and acknowledgement order are unchanged. A
  receipt still needs both immutable objects.
- Python custody readers, WAL sampling, the support export and the Go audio
  merge worker accept both forms. Each bounds the stored size and, separately,
  the decompressed size to 4 MiB. Go pushd and listend writers are unchanged.
- `AUDIO_CUSTODY_MANIFEST_GZIP_PERCENT` defaults to 0 and no deployed value is
  set. Readers ship first. Existing manifests are not rewritten.

Rollout, rollback and metrics: [runbook](../../runbooks/audio-durable-outbox.md).
Contract: [durable audio outbox](../audio-custody-and-playback.md#durable-audio-outbox-default-on).
