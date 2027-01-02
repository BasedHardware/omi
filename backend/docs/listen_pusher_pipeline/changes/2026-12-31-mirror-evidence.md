# Shadow mirror evidence

Listen emits one JSON stdout row per completed mirror so INFO sampling cannot remove comparison rows.
Queue drops include the mirror ID. The [join](../audio-custody-and-playback.md#shadow-custody-comparison)
excludes idle Listen drops and treats a pushd drop alone as missing for a completed Listen socket.
Python remains primary. The default is 0% and the proposed 0.25% shadow sample requires Release checks.
See [mirror tests](../../../tests/unit/test_custody_mirror.py).
