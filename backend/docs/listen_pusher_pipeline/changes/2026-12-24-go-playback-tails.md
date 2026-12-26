# Play the rest of an extended Go upload

SCA-10833 and SCA-10741. A phone can send A and later A+B at the same start. The save keeps A
and cuts B from the original PCM at A's exact sample count, but only when the hash of that first
part is the stored object's `pcm_sha256`. If another piece starts there, it repeats the check. Only
the object name rounds to milliseconds. Everything else under the name stays a counted conflict:
other audio of any length, a longer stored object (nothing proves what its start holds), missing
metadata, or a cut too short to get its own name. The dry run still estimates from metadata alone.

Tails use the existing conversation prefix, owner gate and [late erasure](2026-12-23-go-session-audio-purge.md).
A busy gate leaves the task retryable. A final protection refusal stops publication and retirement.
An error during cleanup preserves the original exception. The dispatcher scans audio first so an
unrelated queue failure cannot hide overdue erasures.

Roll the [Python services](../../runbooks/batch-runtime-ramp.md#playable-audio-for-go-uploads)
before workerd, then provision the conflict alert. The existing save switch applies.
No new state, column or migration. A conflict is not retried on a timer. The backfill
script asks for conflicts settled before this change: run it after the last old Python service has
stopped, and again after a rollback. See the [store contract](../../../../backend-go/internal/adapters/sessionstore/README.md#playable-audio),
[save tests](../../../tests/unit/test_go_session_audio.py) and [purge tests](../../../tests/unit/test_go_session_audio_purge.py).
