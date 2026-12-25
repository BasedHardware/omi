# Transcription shadow deleted (SCA-10339)

The retired Parakeet final-pass shadow (ruling: R-20261128-01) is removed with its
`TRANSCRIPTION_SHADOW_*` settings. Production served it off with the kill switch set, so
finalization behaves the same. Results already stored under
`users/{uid}/conversations/{id}/transcription_shadow_results` stay with their conversation and
are removed by conversation and account deletion as before. The sync final pass and its
`TRANSCRIPTION_FINAL_PASS_*` settings are unchanged.
