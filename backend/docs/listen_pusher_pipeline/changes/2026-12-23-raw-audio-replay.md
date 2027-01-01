# Raw audio replay and the partly covered pack fix

SCA-10536. `scripts/raw_audio_replay.py` compares playback and batch units with and without the `chunks/` PCM
copy, read-only and as aggregates. The [runbook](../../runbooks/raw-audio-replay.md) lists every case where the
original cannot replace the copy today. No writer changed.

The replay's synthetic recordings exposed one reader defect. A continuous raw pack that earlier coverage partly
owned entered a batch unit whole, at its trimmed start, repeating audio and moving the rest late. Batch now takes
only the uncovered samples, and playback accepts an upsampled tail that ends one sample early.

`RAW_PACK_FRAGMENT_CUT_ENABLED` defaults on; false restores the previous placement. Read
`omi_audio_raw_fragment_cuts_total{outcome}`: `cut` is the new path, `whole_pack` the old one.

`backend-go` needs no change: its playback worker already cuts these packs, and it has no batch unit cutter.
