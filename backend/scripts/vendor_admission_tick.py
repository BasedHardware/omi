"""Release entry point: python -m scripts.vendor_admission_tick < aggregate-snapshot.json.

One invocation per minute. The input must contain a verified sender epoch,
shared demand/budget inputs and both providers. No account or audio data.
"""

import json
import sys

from utils.batch_pipeline import vendor_admission as admission


def tick(client, snapshot):
    if not admission.epoch() or snapshot['verified_sender_epoch'] != admission.epoch():
        raise ValueError('unverified sender epoch')
    if snapshot.get('workerd_paid_routes_disabled') is not True:
        raise ValueError('workerd paid routes must be disabled')
    providers = snapshot['providers']
    if set(providers) != set(admission.MAXIMUM):
        raise ValueError('incomplete provider snapshot')
    common = {
        name: snapshot[name] for name in ('sampled_at', 'capture_rate', 'capture_hours', 'micros_per_capture_hour')
    }
    for service, settings in providers.items():
        if not admission.publish(client, service, **common, **settings):
            raise ValueError('stale or duplicate vendor snapshot')


if __name__ == '__main__':
    from database.redis_connection import create_bounded_redis_client

    tick(create_bounded_redis_client(0.5), json.load(sys.stdin))
