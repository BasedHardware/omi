# Legacy sync speaker assignment uses voice evidence

Legacy sync keeps match-derived `sync_embedding` labels. Names in transcript
text no longer create people or assign `sync_text` on the normal sync path.
Existing segment decisions remain subject to the usual label precedence.

The transcription-shadow comparison explicitly opts into the existing
text-identity fallback so the legacy comparison retains its behavior. This
change adds no rollout flag and leaves the transcription-shadow gates in place.

The sync contact-guard, transcription-preference, and voiceprint-authority
unit tests cover text-only introductions and retained voice matches. After
rollout, verify that normal sync produces no new settled `sync_text` labels
and that serving voice coverage is established before retiring `sync_embedding`.
