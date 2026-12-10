# Owner comparison receipt for personal extraction

The default-on quality guard suppresses memories, action items and short tasks
when every segment establishes the owner's absence. A `no_match` segment
requires a resolved speaker pass with a stored owner comparison receipt.
Unenrolled users, unknown or ambiguous voices, and cards protected by user
authority retain their existing extraction behavior.

The receipt travels with the existing conversation write. Audio, transcript,
notes and Home visibility retain their existing admission paths. Set
`CONVERSATIONS_V3_QUALITY_GUARDS=off` to disable the quality guard.

[Pipeline contract](../../listen_pusher_pipeline.mdx) · ruling: R-20261026-02
