"""The persona routes hide, show and delete a sold app like the app routes do."""

import asyncio
import json
import os

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault('ENCRYPTION_SECRET', 'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv')

import pytest  # noqa: E402

import database.persona_sources as persona_sources  # noqa: E402
import routers.apps as apps_routes  # noqa: E402
import utils.app_subscription_stops as stops  # noqa: E402
from tests.unit._app_subscription_world import later, world  # noqa: E402,F401


@pytest.fixture
def persona(world, monkeypatch):
    world.app().update(
        capabilities=['persona'],
        category='personality-emulation',
        username='x',
        author='A',
        description='d',
        image='i',
        payment_link_id='link',
    )
    world.stripe.link('link')
    world.stripe.add('sub_1')
    for name in ('invalidate_approved_apps_cache', 'invalidate_popular_apps_cache', 'delete_app_cache_by_id'):
        monkeypatch.setattr(apps_routes, name, lambda *a: None)
    monkeypatch.setattr(apps_routes, '_start_rebuild', lambda *a: None)
    monkeypatch.setattr(apps_routes, 'get_available_app_by_id', lambda *a, **k: dict(world.app()))
    monkeypatch.setattr(apps_routes, 'has_valid_admin_key', lambda key: key == 'admin')
    monkeypatch.setattr(persona_sources, 'get_firestore_client', lambda: world.store)
    monkeypatch.setattr(persona_sources, 'transactional', lambda fn: lambda tx: (fn(tx), tx.commit())[0])
    monkeypatch.setattr(persona_sources, 'is_creator_deletion_blocked_for_write', lambda *a, **k: False)
    return world


def _edit(**fields):
    asyncio.run(apps_routes.update_persona('app', persona_data=json.dumps(fields), file=None, uid='creator'))


def test_hiding_a_persona_orders_the_stop_and_showing_it_only_reopens_checkout(persona):
    _edit(private=False)  # it is public already
    _edit(description='new')
    assert persona.app()['description'] == 'new' and persona.store.order() is None
    _edit(private=True)
    assert persona.app()['private'] is True and persona.store.order()['reason'] == 'unpublished'
    stops.run_due(later(days=7))
    stops.run_due(later(days=9))
    assert persona.stripe.ending() == {'sub_1'} and persona.stripe.on() == set()
    _edit(private=False)
    assert persona.app()['private'] is False
    stops.run_due(later())
    assert persona.stripe.ending() == {'sub_1'} and persona.stripe.on() == {'link'}


def test_an_admin_who_deletes_a_persona_orders_the_stop(persona):
    persona.store.docs[('plugins_data', 'free')] = {'uid': 'creator', 'status': 'approved', 'approved': True}
    apps_routes.delete_persona('app', secret_key='admin')
    apps_routes.delete_persona('free', secret_key='admin')
    assert {key for key in persona.store.docs if key[0] == 'plugins_data'} == set()
    assert persona.store.order()['reason'] == 'deleted' and persona.store.order('free') is None
    stops.run_due(later())
    assert persona.stripe.ending() == {'sub_1'} and persona.stripe.on() == set()
