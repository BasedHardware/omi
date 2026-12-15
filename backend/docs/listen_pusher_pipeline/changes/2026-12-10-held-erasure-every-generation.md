# Held-audio erasure deletes every stored generation

`cap_hold_erasure.erase` (owner cancel of a held upload, and hold recovery after transcription) deleted each held
object without a generation. The private sync bucket keeps object versions and has no noncurrent cleanup under
`chunks/`, so that delete only hid the audio (issue #27924). On a real GCS bucket the eraser now lists each exact
path with `versions=True` and deletes every generation with `if_generation_match`; a generation that is already gone
is treated as erased. The local storage provider and test doubles keep the plain delete.

Generations left behind by earlier erasures, and the noncurrent lifecycle rule for `chunks/`, are not changed here.
The fix takes effect with the backend release and can be rolled back by reverting the change.
