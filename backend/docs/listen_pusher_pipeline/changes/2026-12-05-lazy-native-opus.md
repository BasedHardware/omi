# Load native Opus at the codec boundary

The X connector sync job imports shared storage code during startup. Importing
`utils.other.audio_opus` and reading Opus packet headers to determine duration
both work without the native library. The helper loads `opuslib` when encoding
or decoding needs the codec. Both operations still require the Python package
and native `libopus`. The stored packet format and original PCM length are
unchanged. No flag or audio image rollout is needed.

The optional-codec tests simulate an unavailable Opus import and verify that
storage still imports and an encode reports the missing native dependency.
The native-codec tests exercise the PCM-to-Opus-to-PCM round trip, including
trimming padding from a partial final frame. The job's source-closure test
checks that Opus is outside the reviewed startup dependency set and rejects
a newly reachable Opus import. The Linux amd64 job image smoke passed with
301 probe targets and the entrypoint import made zero Opus import attempts
during implementation. [PR #27383 verification](https://github.com/BasedHardware/omi/pull/27383)
