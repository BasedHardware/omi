"""Deterministic app route dependencies for the isolated Python recorder."""

import base64
import json
import os
from types import SimpleNamespace


def configure_apps(unit, when, clock, cost, stub):
    if ['Authorization', 'Bearer wrong'] in when['headers']:
        # The e2e environment otherwise treats a rejected login as its local test user.
        from unittest.mock import Mock

        from firebase_admin import auth

        os.environ['LOCAL_DEVELOPMENT'] = 'false'
        auth.verify_id_token = Mock(side_effect=auth.InvalidIdTokenError('synthetic rejection'))

    if unit == 'app-tasks':
        # The SDK meter omits aggregation queries. Use the product billing ledger.
        from database import action_items

        original_count = action_items._count_query

        def metered_count(*args, **kwargs):
            count, billed = original_count(*args, **kwargs)
            cost.add_firestore_operations(document_reads=billed)
            return count, billed

        action_items._count_query = metered_count

    if unit == 'app-keys' and when['method'] == 'POST':
        # Freeze only the route's two entropy sources. Python builds the label,
        # digest, response and stored document itself.

        from ulid import ULID
        from routers import apps as app_routes
        from utils import apps as app_utils

        instant = int(clock.timestamp() * 1000).to_bytes(6, 'big')
        app_routes.ULID = lambda: ULID.from_bytes(instant + bytes(range(16, 26)))
        app_utils.secrets = SimpleNamespace(token_hex=lambda n: bytes(range(n)).hex())

    if unit == 'app-installs':
        import httpx

        from routers import apps as app_routes

        def targets(url):
            if httpx.URL(url).path == '/unsafe':
                raise app_routes.UnsafeWebhookURLError('test')
            return [(url, {'headers': {}, 'extensions': {}})]

        def setup(request):
            assert request.url.host == 'setup.example.test'
            assert request.url.query == b'keep=1&uid=uid-test-w1'
            if request.url.path == '/garbage':
                return httpx.Response(200, text='invalid')
            return httpx.Response(
                503 if request.url.path == '/outage' else 200,
                json={'is_setup_completed': request.url.path == '/ok'},
            )

        app_routes.safe_request_targets = targets
        app_routes.get_pinned_delivery_client = lambda: httpx.AsyncClient(transport=httpx.MockTransport(setup))

    if unit == 'app-notification':
        from models import notification_message
        from utils import notifications

        notification_message.uuid = SimpleNamespace(uuid4=lambda: '00000000-0000-4000-8000-000000000007')

        def send_each(messages):
            responses = []
            for message in messages:
                stub.calls.append({'lane': 'fcm', 'message': json.loads(str(message))})
                if message.token == 'gone':
                    responses.append(SimpleNamespace(success=False, exception=SimpleNamespace(code='NOT_FOUND')))
                else:
                    responses.append(SimpleNamespace(success=True))
            if messages[0].notification.body == 'fail':
                raise RuntimeError('synthetic outage')
            return SimpleNamespace(responses=responses)

        notifications.messaging.send_each = send_each

    if unit == 'app-oauth':
        from routers import oauth

        # Set the page variable after Firestore binds its isolated emulator project.
        os.environ['FIREBASE_PROJECT_ID'] = 'demo-consent'
        oauth.secrets = SimpleNamespace(
            token_urlsafe=lambda n: base64.urlsafe_b64encode(bytes(range(n))).rstrip(b'=').decode()
        )

    if unit == 'app-reauthorize':
        import httpx

        from utils import mcp_client

        async def metadata(client, method, url, **kwargs):
            request = httpx.Request(method, url)
            host = request.url.host
            if host == 'challenge.example.test' and method == 'POST':
                return httpx.Response(
                    401,
                    headers=[
                        ('www-authenticate', 'Basic realm="example"'),
                        ('www-authenticate', 'Bearer resource_metadata="https://fallback.example.test/oauth-protected-resource"'),
                    ],
                )
            if host == 'redirect.example.test':
                return httpx.Response(302, headers={'location': 'https://login.example.test/meta'}, request=request)
            if host == 'fallback.example.test' and 'oauth-protected-resource' in url:
                return httpx.Response(200, json={'authorization_servers': ['https://login.example.test']})
            if host not in ('login.example.test', 'optional.example.test'):
                return httpx.Response(404, request=request)
            return httpx.Response(
                200,
                json={
                    'authorization_endpoint': 'https://login.example.test/authorize',
                    'token_endpoint': 'https://login.example.test/token',
                    'scopes_supported': ['openid', 'profile'] if host == 'login.example.test' else 'ab',
                },
            )

        mcp_client.pinned_request = metadata
        mcp_client.secrets = SimpleNamespace(
            token_urlsafe=lambda n: base64.urlsafe_b64encode(bytes(range(n))).rstrip(b'=').decode()
        )
