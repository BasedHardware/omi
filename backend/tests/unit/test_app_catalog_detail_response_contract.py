"""App details preserve the fields shared by released clients."""

import os

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

from models.app import App  # noqa: E402


def _app_payload():
    return {
        'id': 'app1',
        'name': 'Catalog App',
        'description': 'Does things',
        'image': 'https://example.com/icon.png',
        'category': 'productivity',
        'author': 'Someone',
        'capabilities': {'chat', 'external_integration'},
        'approved': True,
        'private': False,
        'installs': 12,
        'rating_avg': 4,
        'rating_count': 2,
        'is_paid': False,
        'price': 0,
        'enabled': True,
        'external_integration': {'auth_steps': [{'name': 'Connect', 'url': 'https://example.com/oauth'}]},
        'twitter': {'handle': 'legacy-object'},
        'reviews': [{'uid': 'u1', 'rated_at': '2026-07-06T10:00:00Z', 'score': 5, 'review': 'nice'}],
        'chat_tools': [
            {
                'name': 'tool',
                'description': 'Runs a tool',
                'endpoint': 'https://example.com/tool',
            }
        ],
        'payment_product_id': 'prod_123',
    }


def test_v1_app_detail_response_preserves_shared_client_fields():
    response = App.model_validate(
        {
            **_app_payload(),
            'uid': 'owner1',
            'status': 'approved',
            'chat_prompt': 'chat',
            'memory_prompt': 'memory',
            'persona_prompt': None,
            'payment_plan': None,
            'username': 'owner',
            'created_at': '2026-07-06T10:00:00Z',
        }
    )

    app = response.model_dump()
    assert app['id'] == 'app1'
    assert app['external_integration']['auth_steps'][0]['name'] == 'Connect'
    assert app['reviews'][0]['uid'] == 'u1'
    assert app['chat_tools'][0]['name'] == 'tool'
    assert app['payment_product_id'] == 'prod_123'
