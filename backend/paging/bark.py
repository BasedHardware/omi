"""Bark delivery of preconfigured, counts-only operations pages."""

import httpx

from .publisher import QUEUE_ROUTES, REDIS

BARK_ENDPOINT = 'https://api.day.app/push'
REDIS_PANEL = 'https://monitor.omi.me/d/omi-resilience-fallbacks?viewPanel=2'


# Fixed server-owned destinations and content. Webhook annotations cannot
# change the page recipient, message, or URL.
PAGES = {
    (REDIS.route_id, REDIS.recipient, REDIS.channel): (
        'Serving Redis degraded',
        'Check the serving-network Redis probe and cache-write failures.',
        REDIS_PANEL,
    ),
    **{
        (route.route_id, route.recipient, route.channel): (
            'Omi queue deadline' if uid.endswith('deadline') else 'Omi queue stopped draining',
            f'{queue}: check the queue and its consumer.',
            'https://monitor.omi.me/alerting/grafana/' + uid + '/view',
        )
        for (uid, queue), route in QUEUE_ROUTES.items()
    },
}


class Bark:
    def __init__(self, device_key, client):
        self.device_key = device_key
        self.client = client

    def send(self, route, recipient, channel):
        page = PAGES.get((route, recipient, channel))
        if page is None:
            return 'failed', 'destination_unconfigured'
        body = {
            'device_key': self.device_key,
            'title': page[0],
            'body': page[1],
            'group': 'page-wake',
            'level': 'critical',
            'volume': '5',
            'call': '1',
            'url': page[2],
        }
        try:
            response = self.client.post(BARK_ENDPOINT, json=body, timeout=5, follow_redirects=False)
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout):
            return 'retryable', 'no_connection'
        except httpx.HTTPError:
            return 'unknown', 'transport_ambiguous'

        if response.status_code == 429:
            return 'retryable', 'rate_limited'
        if response.status_code in (400, 401, 403, 404, 410, 422):
            return 'failed', 'provider_rejected'
        if response.status_code == 200:
            try:
                result = response.json()
                if isinstance(result, dict) and result.get('code') == 200:
                    return 'provider_accepted', 'bark_ok'
            except ValueError:
                pass
        return 'unknown', 'provider_response_ambiguous'
