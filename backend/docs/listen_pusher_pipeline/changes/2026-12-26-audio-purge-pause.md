# Pause of the audio purge for released recordings

`CONVERSATIONS_V3_AUDIO_PURGE_PAUSED`, on by default, keeps the v3 sweep from starting its
`audio_purges` phase. The purge stays owed and the other four phases run as before. While it is on, a
conversation delete also leaves an upload original that other conversations are linked to. The deleted
conversation's own files, account erasure and operator erasures do not change. See the
[recovery sweep](../../runbooks/conversations-v3.md#recovery-sweep) for the signals and how to resume.
