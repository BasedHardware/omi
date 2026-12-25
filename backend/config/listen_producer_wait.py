"""How long a returning phone waits for its old connection to let go of the recording (SCA-9435)."""

import os

# Seconds after the first ``busy`` at which the claim is tried again.
TRY_AT = (1.0, 2.0, 3.5, 5.5, 8.0, 10.0, 12.5, 15.0)
# A holder that said ``closing`` is storing its sound; any other wait ends here.
WAIT_SECONDS = 10.0
# A holder that received no packet for this long has lost its phone. Asked earlier, it watches until then.
SILENT_SECONDS = 5.0
# A request the holder has not seen by then lapses: whoever asked has been refused.
REQUEST_SECONDS = 15.0
# An ``in_use`` answer describes the holder at that moment only.
ANSWER_SECONDS = 10.0
# Per process: 32 connections of at most 512 KiB hold 16 MiB. Ten seconds of PCM16 at 16 kHz is 320 KB.
MAX_WAITING = 32
MAX_BYTES = 512 * 1024


def enabled() -> bool:
    """``ops_kill``, default on: ``LISTEN_PRODUCER_WAIT_ENABLED=false`` refuses a busy recording at once."""
    return os.getenv('LISTEN_PRODUCER_WAIT_ENABLED', 'true').strip().lower() not in {'false', '0', 'off', 'no'}


def sends_each_packet_once(user_agent: str | None) -> bool:
    """Whether every packet of this connection was handed to it alone.

    The app gives a packet to its one current socket. Android's background socket (okhttp) runs beside it, hears the
    same pendant and queues packets before it opens, so neither side of a wait may be one.
    """
    return (user_agent or '').startswith('Dart/')
