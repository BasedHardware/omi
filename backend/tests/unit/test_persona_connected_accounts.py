"""A null or missing persona `connected_accounts` never aborts the migration or prompt generation.

Migration: one bad persona aborted the whole `update_omi_persona_connected_accounts` run.
Prompt: `persona['connected_accounts']` raised KeyError/TypeError on a missing or `null` value.

Seam: functions are called directly with collaborators patched; no HTTP, Firestore or LLM.
"""

import asyncio
import contextlib
from unittest.mock import MagicMock

import pytest

import routers.apps as apps_router
import utils.apps as utils_apps


async def _run_blocking(executor, fn, *args, **kwargs):
    return fn(*args, **kwargs)


# ---------- connected_accounts migration ----------


def test_migration_continues_past_a_bad_persona(monkeypatch):
    personas = [
        {'id': 'bad', 'name': 'Bad', 'capabilities': ['persona'], 'connected_accounts': None},
        {'id': 'good', 'name': 'Good', 'capabilities': ['persona']},
        {'id': 'done', 'name': 'Done', 'connected_accounts': ['omi']},
    ]
    written = []

    async def _prompt(uid, persona):
        if persona['id'] == 'bad':
            raise RuntimeError('llm down')
        return 'prompt'

    monkeypatch.setattr(apps_router, 'run_blocking', _run_blocking)
    monkeypatch.setattr(apps_router, 'generated_compute_configured', lambda: False)
    monkeypatch.setattr(apps_router, 'get_omi_persona_apps_by_uid_db', lambda uid: personas)
    monkeypatch.setattr(apps_router, 'generate_persona_prompt', _prompt)
    monkeypatch.setattr(apps_router, 'generate_persona_desc', lambda uid, name, sources: 'desc')
    monkeypatch.setattr(
        apps_router, 'save_persona_edit', lambda pid, uid, edit, *, connect, **_: written.append((pid, connect))
    )
    monkeypatch.setattr(apps_router, 'delete_app_cache_by_id', lambda pid: None)

    asyncio.run(apps_router.update_omi_persona_connected_accounts('uid-1'))

    assert written == [('good', 'omi')]


# ---------- generate_persona_prompt ----------


@pytest.mark.parametrize('persona', [{'name': 'Ada'}, {'name': 'Ada', 'connected_accounts': None}])
def test_generate_persona_prompt_tolerates_missing_connected_accounts(monkeypatch, persona):
    async def _rb(executor, fn, *args, **kwargs):
        if fn is utils_apps.get_user_name:
            return 'Ada'
        if fn in (utils_apps.get_conversations, utils_apps.visible_cards) or isinstance(fn, MagicMock):
            return []
        return 'condensed'

    monkeypatch.setattr(utils_apps, 'run_blocking', _rb)
    monkeypatch.setattr(utils_apps, 'MemoryService', MagicMock())
    monkeypatch.setattr(utils_apps, 'track_usage', lambda *a, **k: contextlib.nullcontext())
    twitter = MagicMock(side_effect=AssertionError('twitter must not be read'))
    monkeypatch.setattr(utils_apps, 'get_twitter_timeline', twitter)

    prompt = asyncio.run(utils_apps.generate_persona_prompt('uid-1', persona))

    assert 'Ada' in prompt
    twitter.assert_not_called()
