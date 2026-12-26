# A refused account's waiting sound goes to no recogniser

Before, a frame that waited for the archive while the account check refused the account (close code 4005) was still
given to the server's recogniser afterwards. The refusal was asked for only once the frame had been recognised.

Now `_flush_stt_buffer` asks before it opens a stream and again before it hands sound over, and the two-channel path
asks before it hands a frame over. It asks again before each retry, because the refusal can arrive while a replacement
for a dead recogniser is dialed, and that replacement gets no earlier sound either. Sound that was waiting is dropped
from the recogniser's buffer. This includes the last flush when the connection ends. Sound that a recogniser's queue
took before the refusal can still go out.

When the check itself is unavailable (close code 1013) nothing changes: that account is not refused.
