Listen now gives up on a write to the phone after ten seconds. A phone that
stopped reading while still uploading could hold a keepalive, transcript or edge
control write open forever, so the 90-second idle reap never ran. A timeout ends
the session like a departed phone and never closes it 1011. Sound already read
from the phone is still stored first.

Stored Opus decode now rejects a header that disagrees with its packets: more
than 7200 s of packets, an odd or overstated PCM length, or a length that would
drop a whole frame. The encoder and the stored format are unchanged.
