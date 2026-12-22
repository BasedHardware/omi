# Reuse verified reads after fresh audio discovery

SCA-6215 keeps fresh listings and uses their generation and metageneration
to avoid repeated metadata reads during retained admission, partial runs,
gap fill and lease append. Unchanged Coldline sources can reuse verified
decode facts. Gapped playback inventory reuses verified encoded manifests
after a fresh unique listing. Neither path changes retention or WAL release.

See the [default-on switches](../audio-custody-and-playback.md#pusher-playback-inventory-manifest-reuse)
and [readback and rollback](../../runbooks/private-sync-inventory-manifest-reuse.md#sca-6215-listed-reads).
