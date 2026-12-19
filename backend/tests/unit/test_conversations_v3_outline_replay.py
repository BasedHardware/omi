"""Synthetic builder passes. No gateway or production data."""

from datetime import timedelta

import pytest

from tests.unit.test_conversations_v3_review import AT, builder  # noqa: F401
from tests.unit.test_reliability_experiment_outline_keep_stored import afternoon, morning, passes  # noqa: F401
from tests.unit.test_conversations_v3_outline_compact_reuse import group
from utils.conversations.v3 import metrics, outline, outline_replay, service


@pytest.mark.asyncio
@pytest.mark.parametrize('mode,expected', [('same', 2), ('off', 3), ('revision', 3), ('context', 3), ('prompt', 3)])
async def test_displaced_paid_result(passes, monkeypatch, mode, expected):
    run, calls, stored = passes
    monkeypatch.setenv('OMI_V3_OUTLINE_POLICY', 'key_np')
    # The production byte bound drops older rows once the current pass fills it.
    monkeypatch.setattr(outline, 'STORED_OUTLINE_BYTES', 1)
    recording = morning()
    recording['morning']['_v3_revision'] = AT
    first = await run(recording)
    paid = stored[0]['entries']
    displaced = await run(afternoon())
    assert stored[0]['replay_only'] and 'c_key' not in stored[0] and 'lines_key' not in stored[0]
    if mode == 'off':
        monkeypatch.setenv('OMI_V3_OUTLINE_REPLAY', 'off')
    elif mode == 'revision':
        recording['morning']['_v3_revision'] += timedelta(seconds=1)
    elif mode == 'context':
        monkeypatch.setattr(service.context, 'outline_sources', lambda *a: ({'profile_text': 'changed'}, [], []))
    elif mode == 'prompt':
        monkeypatch.setenv('OMI_OUTLINE_CACHE_PREFIX', 'off')
    if mode in ('same', 'off'):
        reserve = stored[0]
        empty = await run({})
        assert empty is not displaced
        assert len(calls) == 2
        assert [row for row in stored if row.get('replay_only')] == ([reserve] if mode == 'same' else [])
    before = metrics.OUTLINE_REPLAY_INPUT._value.get()
    again = await run(recording)
    assert len(calls) == expected
    if mode == 'same':
        assert metrics.OUTLINE_REPLAY_INPUT._value.get() > before
        assert stored[0]['replay_only'] and stored[0]['entries'] == paid
        assert [r['structured'] for r in first[4]] == [r['structured'] for r in again[4]]
    else:
        assert metrics.OUTLINE_REPLAY_INPUT._value.get() == before


def test_identity_and_deletion(monkeypatch):
    stretch = group(3)
    recording = {'r1': {'_v3_revision': AT, 'sync_content_revision': 3}}

    def key(owner='a', messages=(), policy='key'):
        return outline_replay.digest(owner, stretch, messages, policy, recording)

    original = key()
    assert original and original == key()
    reserve = {original: {'entries': [{'title': 'private'}]}}
    assert outline_replay.lookup(reserve, original, ()) == reserve[original]['entries']
    other = key('b')
    assert other and outline_replay.lookup(reserve, other, ()) is None
    assert original not in (key(messages=[('human', 'changed')]), key(policy='key_np'))
    with monkeypatch.context() as patch:
        patch.setattr(outline_replay, 'CONTRACT', 'new-model-or-schema')
        assert key() != original
    stretch[outline.OUTLINE_LANGUAGE] = 'fr'
    assert key() != original
    del stretch[outline.OUTLINE_LANGUAGE]
    recording['r1']['sync_content_revision'] += 1
    assert key() != original
    recording['r1']['deleted'] = True
    assert key() is None
    recording.clear()
    assert key() is None


def test_retention_is_bounded_and_excludes_failed_and_legacy_rows():
    previous = [{'paid_digest': str(i), 'entries': [{'title': str(i)}]} for i in range(40)]
    previous.extend(
        [
            {'entries': [{}]},
            {'paid_digest': 'bad', 'entries': [{'_outline_failed': True}]},
            {'paid_digest': 'huge', 'entries': [{'title': 'x' * 40000}]},
        ]
    )
    kept = outline_replay.retain(previous, [])
    assert [r['paid_digest'] for r in kept] == [str(i) for i in range(24, 40)]


def test_replay_contract_tracks_gateway_route():
    from pathlib import Path
    import yaml

    config = Path(__file__).resolve().parents[2] / 'llm_gateway/config/generated_route_overrides.yaml'
    routes = yaml.safe_load(config.read_text())['generated_route_overrides']
    route = next(row for row in routes if row['feature'] == 'conversation_v3_outline')
    primary = route['primary']
    assert outline_replay.CONTRACT.split('/')[:3] == [
        primary['provider'],
        primary['model'],
        route['provider_options']['reasoning_effort'],
    ]


@pytest.mark.asyncio
async def test_paired_paid_and_replayed_outlines(builder):
    """Use the actual parser and both renderers with the builder's deterministic gateway substitute."""
    from datetime import timezone

    _, calls = builder
    for i in range(300):
        stretch = group(1 + i % 50, words=1 + i // 50)
        stretch[outline.OUTLINE_LANGUAGE] = ('fr', 'ja', 'es')[i % 3]
        stretch['lines'][0]['text'] = ('rendez-vous', 'こんにちは', 'mañana')[i % 3] + str(i)
        messages = outline.messages(stretch, timezone.utc) + [('human', 'context')]
        opts = dict(cohesion=False, silence_gap=outline.SILENCE, preview_key=None, flex_owner_deadline=None)
        recordings = {'r1': {'_v3_revision': AT}}

        async def run(rows):
            return await service._derive_outline(
                'u',
                'builder',
                't',
                stretch,
                messages,
                'f',
                {},
                replay=(rows, 'key', recordings),
                **opts,
            )

        paid, extra = await run({})
        rows = outline_replay.retain([{'entries': paid, **extra}], [])
        repeated, flags = await run({extra['paid_digest']: rows[0]})
        assert flags == {'replay_only': True} and repeated == paid
    assert len(calls) == 300
