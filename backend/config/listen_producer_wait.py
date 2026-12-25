"""How long a returning phone waits for its old connection to let go of the recording (SCA-9435)."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
import os

from config.listen_reconnect import utc

# Seconds after the first ``busy`` at which the claim is tried again.
TRY_AT = (1.0, 2.0, 3.5, 5.5, 8.0, 10.0, 11.0, 12.0, 13.0, 14.0, 15.0)
# A holder that said ``closing`` is storing its sound; any other wait ends here.
WAIT_SECONDS = 10.0
# A holder that received no packet for this long has lost its phone. Asked earlier, it watches until then.
SILENT_SECONDS = 5.0
# A request the holder has not seen by then lapses: whoever asked has been refused.
REQUEST_SECONDS = 15.0
# An ``in_use`` answer describes the holder at that moment only.
ANSWER_SECONDS = 10.0
# Per process. The worst ten seconds of Dec 18-25, 2026 refused 114 connections on one pod.
MAX_WAITING = 256
# Of one connection, and of all together. Ten seconds of a pendant's Opus counts as about 240 KB.
MAX_BYTES = 512 * 1024
MAX_TOTAL_BYTES = 16 * 1024 * 1024
# Earlier app builds could count sound as delivered once it was sent, so a refusal after a wait would leave a gap in
# the phone's own file. 1789 is the first build checked not to.
MIN_APP_BUILD = 1789


def enabled() -> bool:
    """``ops_kill``, default on: ``LISTEN_PRODUCER_WAIT_ENABLED=false`` refuses a busy recording at once."""
    return os.getenv('LISTEN_PRODUCER_WAIT_ENABLED', 'true').strip().lower() not in {'false', '0', 'off', 'no'}


def sends_each_packet_once(user_agent: str | None) -> bool:
    """Whether every packet of this connection was handed to it alone.

    The app gives a packet to its one current socket. Android's background socket (okhttp) runs beside it, hears the
    same pendant and queues packets before it opens, so neither side of a wait may be one.
    """
    return (user_agent or '').startswith('Dart/')


@dataclass
class Waiter:
    """A connection that may wait for a recording another one still holds."""

    connected_at: datetime
    # It holds packets the phone already sent, so a recording it takes must not have them too.
    holding: bool = False
    # Token and session of the holder it found. Only that holder's own release can vouch for the packets.
    holder: tuple | None = None


def _age(now, value):
    at = utc(value)
    return None if at is None else (now - at).total_seconds()


def open_request(state: Mapping, now: datetime) -> Mapping | None:
    """The unanswered hand-over request made to this row's current holder, while it is fresh."""
    request = state.get('handover')
    if (
        state.get('phase') != 'active'
        or not isinstance(request, Mapping)
        or request.get('token') != state.get('token')
        or request.get('answer')
    ):
        return None
    age = _age(now, request.get('asked_at'))
    return request if age is not None and age <= REQUEST_SECONDS else None


def holder_answer(state, now) -> str | None:
    """What a waiter hears: the holder's fresh answer, ``busy`` while a request is open, None if nobody asked."""
    if open_request(state, now) is not None:
        return 'busy'
    last = state.get('handover')
    if isinstance(last, Mapping) and last.get('token') == state.get('token') and last.get('answer'):
        age = _age(now, last.get('answered_at'))
        limit = REQUEST_SECONDS if last['answer'] == 'closing' else ANSWER_SECONDS
        if age is not None and age <= limit:
            return last['answer']
    return None
