"""Measure a single cold speech session, excluding fixture snapshots."""
import asyncio
from unittest.mock import patch

import live
from parity.port_goldens.app import _Cost, _count_query_shape
from testing.firestore_operation_meter import install_firestore_meter, measure, suspend_meter


async def cost(db, url):
    meter = _Cost()
    install_firestore_meter()
    _count_query_shape(meter)
    snapshot = live.snapshot

    async def inspect(*args):
        with suspend_meter():
            return await snapshot(*args)

    with patch.object(live, 'snapshot', inspect), measure(meter):
        trace = await live.record(db, url, 0, '{}', 'speech')
    assert trace['end']['receipt']['status'] == 'drained'
    print('Cold speech session', meter.summary(), flush=True)


asyncio.run(live.main(cost))
