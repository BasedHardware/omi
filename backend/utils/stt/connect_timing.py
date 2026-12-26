"""How long opening a new connection to a speech vendor takes and how it fails. Numbers only.

httpx reports the steps of a new connection through its ``trace`` extension; a reused connection reports none. The
TCP step covers every address of the vendor's name: httpx tries them in turn, and the synchronous client gives each
its own full limit. So an ``ok`` longer than the limit means an address was dead, not that the limit is too tight.
"""

import time

import httpcore
from prometheus_client import Histogram

CONNECT_SECONDS = Histogram(
    'omi_batch_pipeline_vendor_connect_seconds',
    'Seconds to open one new connection (name lookup, TCP to each address in turn, TLS) to a speech vendor. How it '
    'ended: ok, or the step that failed and whether it ran out of time; a failed name lookup is a tcp_error',
    ['vendor', 'outcome'],
    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 20, 30, 60, 120),
)
_STEPS = {'connection.connect_tcp': 'tcp', 'connection.start_tls': 'tls'}


class ConnectTimer:
    """Pass ``sync`` or ``awaited`` as the ``trace`` extension of one request."""

    def __init__(self, vendor: str):
        self.vendor = vendor
        self.started: float | None = None

    def sync(self, event: str, info: dict) -> None:
        name, _, stage = event.rpartition('.')
        step = _STEPS.get(name)
        if step is None:
            return
        if stage == 'started':
            self.started = time.monotonic() if self.started is None else self.started
        elif stage == 'failed':
            error = info.get('exception')
            if isinstance(error, Exception):  # A cancelled request says nothing about the vendor.
                self._ended(f'{step}_{"timeout" if isinstance(error, httpcore.ConnectTimeout) else "error"}')
        elif step == 'tls':
            self._ended('ok')

    async def awaited(self, event: str, info: dict) -> None:
        self.sync(event, info)

    def _ended(self, outcome: str) -> None:
        if self.started is not None:
            CONNECT_SECONDS.labels(self.vendor, outcome).observe(time.monotonic() - self.started)
            self.started = None
