"""Experiment ``outline_keep_stored``: a pass keeps the stored outlines of stretches it did not visit.

On main a pass that is not partial writes the stored outline list from the stretches it loaded only, so a
finished stretch another pass later loads again (a late line elsewhere in its recording, a speaker write
that re-arms the recording, an app open) misses the list and is sent to the model again with the same
lines and the same prompt. On, the stored outline of an unvisited stretch stays and the later pass reuses
it. The cache key is the same in both arms, so nothing but an exact repeat is answered from the list. Off
(the default) the list is written exactly as on main.
"""

from datetime import timedelta
from pathlib import Path
import re

import pytest
import yaml

from scripts.check_prometheus_gmp_keep import effective_rules
from config import reliability_experiments
from database import conversations_v3 as store
from tests.unit.test_conversations_v3_review import AT, builder, source
from utils.conversations.v3 import outline, service

EXPERIMENT = 'outline_keep_stored'
LATER = AT + timedelta(hours=1)


@pytest.fixture(autouse=True)
def earlier_outline_path(monkeypatch):
    """This file covers the path ``OMI_V3_OUTLINE_POLICY=off`` keeps as the kill switch."""
    monkeypatch.setenv('OMI_V3_OUTLINE_POLICY', 'off')


def row(fingerprint, **extra):
    return {'fingerprint': fingerprint, 'entries': [{'first_line': 1, 'title': fingerprint}], **extra}


def morning():
    return {'morning': source('morning')}


def afternoon():
    segments = [{'text': 'other speech about a synthetic trip', 'start': 0, 'end': 10}]
    return {
        'afternoon': source(
            'afternoon', started_at=LATER, finished_at=LATER + timedelta(seconds=10), transcript_segments=segments
        )
    }


@pytest.fixture
def passes(builder, monkeypatch):
    """Run builder passes over chosen recordings; the stored list is whatever the last pass committed."""
    committed, calls = builder
    stored = []

    async def run(recordings, *, existing=None, **kwargs):
        def load(*args, **options):
            run.loads.append(options)
            return recordings, dict(existing or {}), list(stored)

        monkeypatch.setattr(store, 'load', load)
        await service.reconcile('u', **kwargs)
        stored[:] = committed[-1][5]
        return committed[-1]

    run.loads = []
    return run, calls, stored


def titles(commit):
    return sorted((row['started_at'], row['structured']['title']) for row in commit[4])


async def open_the_morning(run):
    """Both stretches are outlined, then the app opens the morning's conversation, as the route does: by its id.

    The opened pass is handed both recordings and the conversations the first pass wrote, so the test fixture
    does no scoping of its own: the afternoon stays out of the pass only through the service's on-open
    selection (the opened conversation's ``v3_recording_ids`` and its span). Returns both recordings.
    """
    everything = {**morning(), **afternoon()}
    existing = {row['id']: row for row in (await run(everything))[4]}
    opened = next(cid for cid, row in existing.items() if row['v3_recording_ids'] == ['morning'])
    commit = await run(everything, existing=existing, on_open=True, conversation_id=opened)
    assert run.loads[-1]['conversation_id'] == opened, 'the load is scoped to the opened conversation'
    assert [row['id'] for row in commit[4]] == [opened], 'only the opened conversation was planned'
    return everything


def test_the_experiment_is_registered_and_off_by_default(monkeypatch):
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    assert EXPERIMENT == reliability_experiments.OUTLINE_KEEP_STORED_FLAG_KEY
    assert EXPERIMENT in reliability_experiments.EXPERIMENTS
    assert not reliability_experiments.enabled(EXPERIMENT)


def test_a_partial_pass_keeps_every_unvisited_row_unmarked_as_before():
    cached = [row('a', preview_key='300:a'), row('b'), row('c', preview_key='300:c')]
    kept = outline.with_unvisited(cached, [row('b2')], {'300:c'}, every=True)
    assert kept == [cached[0], cached[1], row('b2')]


def test_only_reusable_model_outlines_are_kept_and_marked():
    failed = {'fingerprint': 'failed', 'entries': [{'first_line': 1, 'title': 'first words', '_outline_failed': True}]}
    cached = [row('old'), failed, row('preview', preview_key='300:x'), row('visited'), row('new')]
    visited = {'fingerprint': 'visited', 'entries': [{'first_line': 1, 'title': 'fresh answer'}]}
    kept = outline.with_unvisited(cached, [visited], set(), every=False)
    assert kept == [{**row('old'), 'kept': True}, {**row('new'), 'kept': True}, visited]


def test_kept_rows_stay_inside_the_row_and_byte_bounds_newest_first(monkeypatch):
    cached = [row(f'old-{index}') for index in range(200)]
    current = [row('current-1'), row('current-2')]
    kept = outline.with_unvisited(cached, current, set(), every=False)
    assert len(kept) == outline.STORED_OUTLINES and kept[-2:] == current
    assert [entry['fingerprint'] for entry in kept[:-2]] == [f'old-{index}' for index in range(74, 200)]

    monkeypatch.setattr(outline, 'STORED_OUTLINE_BYTES', 400)
    small = outline.with_unvisited(cached, current, set(), every=False)
    assert small[-2:] == current and 0 < len(small) < 8
    assert [entry['fingerprint'] for entry in small[:-2]] == [f'old-{index}' for index in range(202 - len(small), 200)]

    # The pass's own rows are never dropped, however many there are.
    many = [row(f'current-{index}') for index in range(150)]
    assert outline.with_unvisited(cached, many, set(), every=False) == many


@pytest.mark.asyncio
async def test_off_a_stretch_another_pass_skipped_is_sent_to_the_model_again(passes, monkeypatch):
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    run, calls, stored = passes

    first = await run(morning())
    await run(afternoon())
    assert len(calls) == 2 and len(stored) == 1  # the morning's outline left the stored list
    again = await run(morning())

    assert len(calls) == 3 and calls[2] == calls[0]  # the same prompt, paid twice
    assert titles(again) == titles(first)


@pytest.mark.asyncio
async def test_on_the_skipped_stretch_reuses_its_stored_outline(passes, monkeypatch):
    monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)
    run, calls, stored = passes
    reused = service.metrics.OUTLINE_REUSE.labels('kept')
    before = reused._value.get()

    first = await run(morning())
    await run(afternoon())
    assert len(calls) == 2 and [entry.get('kept') for entry in stored] == [True, None]
    report = {}
    again = await run(morning(), report=report)

    assert len(calls) == 2 and report['outline_cache_hits'] == 1 and 'outline_calls' not in report
    assert reused._value.get() == before + 1
    assert titles(again) == titles(first)
    # Visited again, the row is this pass's own; the afternoon's is now the kept one.
    assert [entry.get('kept') for entry in stored] == [True, None]
    assert stored[1]['entries'] == first[5][0]['entries']


@pytest.mark.asyncio
async def test_on_changed_lines_are_still_outlined_again(passes, monkeypatch):
    monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)
    run, calls, stored = passes

    await run(morning())
    await run(afternoon())
    grown = morning()
    grown['morning']['transcript_segments'].append({'text': 'one more late line', 'start': 11, 'end': 14})
    await run(grown)

    assert len(calls) == 3 and calls[2] != calls[0]
    # The outline of the shorter stretch stays until it ages out of the bounds; its key can never match again.
    assert [entry.get('kept') for entry in stored] == [True, True, None]


@pytest.mark.asyncio
async def test_on_an_app_open_of_one_conversation_keeps_the_other_outlines(passes, monkeypatch):
    monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)
    run, calls, stored = passes

    everything = await open_the_morning(run)
    # The opened pass visits the morning only. Its key does not depend on the afternoon, so it is a hit,
    # and the afternoon's outline stays in the list as a kept row.
    assert len(calls) == 2 and [entry.get('kept') for entry in stored] == [True, None]
    await run(everything)
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_off_an_app_open_of_one_conversation_drops_the_other_outlines(passes, monkeypatch):
    monkeypatch.delenv(reliability_experiments.ENV, raising=False)
    run, calls, stored = passes

    everything = await open_the_morning(run)
    assert len(calls) == 2 and len(stored) == 1
    await run(everything)
    assert len(calls) == 3 and calls[2] == calls[1]


@pytest.mark.asyncio
@pytest.mark.parametrize('experiment', ['', EXPERIMENT])
async def test_an_app_open_of_an_unknown_conversation_writes_no_outline_list(passes, monkeypatch, experiment):
    monkeypatch.setenv(reliability_experiments.ENV, experiment)
    run, calls, stored = passes

    first = await run({**morning(), **afternoon()})
    kept = list(stored)
    # No such conversation among the loaded ones: the pass ends before the outlines, in both arms.
    assert await run({**morning(), **afternoon()}, on_open=True, conversation_id='not-a-conversation') is first
    assert len(calls) == 2 and stored == kept


@pytest.mark.asyncio
@pytest.mark.parametrize('experiment, expected', [('', 'speech for a synthetic plan'), (EXPERIMENT, 'A plan')])
async def test_a_third_visit_plans_from_the_model_outline_only_when_on(passes, monkeypatch, experiment, expected):
    """A cache key gets two model attempts (``store.outline_attempt``); a third miss plans from the fallback
    outline. No published row is loaded here: one that is keeps its own title in both arms."""
    monkeypatch.setenv(reliability_experiments.ENV, experiment)
    run, calls, _ = passes
    attempts = {}

    def attempt(uid, token, fingerprint, source_ids, **kwargs):
        attempts[fingerprint] = attempts.get(fingerprint, 0) + 1
        return attempts[fingerprint] <= 2

    monkeypatch.setattr(store, 'outline_attempt', attempt)
    for _ in range(2):
        await run(morning())
        await run(afternoon())
    third = await run(morning())

    assert [title for _, title in titles(third)] == [expected]


@pytest.mark.asyncio
async def test_a_backfill_pass_never_keeps_unvisited_rows(builder, monkeypatch):
    monkeypatch.setenv(reliability_experiments.ENV, EXPERIMENT)
    committed, _ = builder
    seen = {}

    async def reconcile_outlines(*args, **kwargs):
        seen.update(kwargs)
        return [], []

    monkeypatch.setattr(service, '_reconcile_outlines', reconcile_outlines)
    monkeypatch.setattr(store, 'load_derive', lambda *a, **kw: ({}, {}, []))
    monkeypatch.setattr(store, 'load', lambda *a, **kw: ({}, {}, []))
    await service.reconcile('u', derive=True, since=AT, until=LATER, run_id='run')
    assert seen['keep_stored'] is False
    await service.reconcile('u')
    assert seen['keep_stored'] is True


@pytest.mark.parametrize('target', ['sync', 'backend_sync', 'backend_integration'])
def test_outline_counters_survive_gmp_relabeling(target):
    config = yaml.safe_load((Path(__file__).resolve().parents[2] / f'deploy/cloud_run_gmp_{target}.yaml').read_text())
    keep = next(
        rule for rule in effective_rules(config['spec']['endpoints'][0]['metricRelabeling']) if rule['action'] == 'keep'
    )
    for counter in (
        service.metrics.OUTLINE_REUSE,
        service.metrics.OUTLINE_REPLAY,
        service.metrics.OUTLINE_REPLAY_INPUT,
    ):
        assert re.fullmatch(keep['regex'], f'{counter._name}_total')
    assert service.metrics.OUTLINE_REUSE._name == 'omi_conversations_v3_outline_reuse'
