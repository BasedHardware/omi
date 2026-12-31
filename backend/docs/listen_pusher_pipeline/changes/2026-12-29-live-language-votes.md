## Refresh language hints when live transcription resumes

[Issue #5465](https://github.com/BasedHardware/omi/issues/5465) reports unexpected languages between otherwise correct words.
Managed multilingual Listen sessions now send a soft English hint for an English primary and use recent final-word agreement
when [opening Soniox](../sync-and-recovery.md#segment-upload-processing-shape). This ships with the existing multilingual
hint policy. There is no extra provider request, strict language lock, or change to stored transcripts.

The idle-close regression in `tests/unit/test_soniox_idle_close.py` checks provider frames before and after conversation rotation.
In `live_stt_language_summary`, `majority_opens` counts successful opens using a vote. `isolated_switches` counts A–B–A
patterns among `labelled_triples` of consecutive labelled words within one conversation. Real bilingual speech can also
produce this pattern. Compare out-of-profile rates against matched pre-release sessions, check failed transcription
separately, and confirm suspected errors against consented audio before attributing a quality improvement.
