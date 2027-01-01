"""Shared archive review and source custody on loopback Firestore."""

import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
from google.cloud.firestore_v1 import document, query

from database import audio_purge, conversation_tombstones as tombstones, merged_sources
from database import privacy_check_metrics as metrics, session_audio_purge_jobs as jobs
from tests.integration.test_audio_link_cleanup_emulator import (
    _pass,
    card,
    due,
    mark_of,
    original,
    setup,  # noqa: F401
)
from tests.integration.test_owed_sources_emulator import (  # noqa: F401
    _check,
    _debts,
    _keep,
    _row,
    bucket,
    merge,
    plane,
    purge_tasks,
    remove,
    route,
    sent,
)
from utils.batch_pipeline import archive_followup as follow

pytestmark = pytest.mark.integration


def test_retry_follows_the_mark_after_a_move(plane, remove, bucket, sent):
    audio = _keep(plane, remove, bucket)
    _row(plane, 'other').delete()
    _row(plane, 'source').delete()
    mark = mark_of(plane, 'source')
    mark.set({'sync_merged_into': 'destination'})
    card(plane, 'destination', id='destination', status='completed')
    _check(plane, sent)
    assert audio.exists() and _debts(plane)
    assert mark.get().to_dict() == {'sync_merged_into': 'destination'}
    _row(plane, 'destination').update({'sync_merged_from': ['source']})
    _check(plane, sent)
    assert audio.exists() and not _debts(plane)


def test_retry_reads_the_mark_in_the_deciding_transaction(plane, remove, bucket, monkeypatch):
    audio = _keep(plane, remove, bucket)
    _row(plane, 'other').delete()
    (debt,) = _debts(plane)
    snapshot = debt.get()
    mark = mark_of(plane, 'source')
    reads = {debt.path: [], mark.path: []}
    get = document.DocumentReference.get

    def trace(ref, *args, **kwargs):
        if ref.path in reads:
            reads[ref.path].append(kwargs.get('transaction'))
        return get(ref, *args, **kwargs)

    monkeypatch.setattr(document.DocumentReference, 'get', trace)
    assert merged_sources.recheck(snapshot) == 'erased'
    assert reads[mark.path] and reads[mark.path] == reads[debt.path]
    assert all(tx is not None for tx in reads[mark.path])
    assert audio.exists()


def test_archive_retry_waits_for_a_current_listing(plane, bucket, sent):
    mark_of(plane, 'source').set({'erased_with': 'parent'})
    card(plane, 'current', sync_merged_from=['source'])
    blob = original(plane, bucket, cid='source')
    jobs.owe_originals(plane.uid, 'source', 'open')
    ref = jobs.originals_ref(plane.client, plane.uid, 'source')
    due(ref)
    assert '"open"' in _pass(sent)[0][1]
    assert ref.get().get('original_due') > jobs._now() and blob.exists()


def test_parent_exception_applies_only_to_the_current_source(plane, bucket, sent):
    card(plane, 'parent', sync_merged_from=['source', 'other'])
    for name in ('source', 'other'):
        card(plane, name, deleted=True, sync_merged_into='end')
    mark_of(plane, 'end').set(
        {'created_at': jobs._now(), 'recording_claimants': [], tombstones.ERASES_VOICE_SAMPLES: True}
    )
    own = original(plane, bucket, cid='source')
    shared = original(plane, bucket, cid='source', name='shared', final_conversation_ids='["source","other"]')
    audio_purge.delete_linked_originals(
        bucket, plane.uid, 'source', real_gcs=False, owner_delete=True, source_of='parent'
    )
    assert not own.exists()
    assert shared.exists()


def test_empty_listing_pages_cost_one_read_each(plane):
    budget = audio_purge._ReviewBudget()
    before = budget.left
    assert not merged_sources.listed_by_a_living(plane.client, plane.uid, 'source', 'source', charge=budget)
    assert before - budget.left == 3 + len(merged_sources.LISTS)


def _result(sent):
    counts = {
        key: metrics.SESSION_AUDIO_PURGE_PASSES.labels(key)._value
        for key in ('clear', 'incomplete', 'error', 'overdue')
    }
    before = {key: counter.get() for key, counter in counts.items()}
    _pass(sent)
    (result,) = [key for key, counter in counts.items() if counter.get() > before[key]]
    return result


def _uncertain(plane, bucket):
    for i in range(32):
        names = [f'a{i % 16}', f'p{i}']
        original(
            plane,
            bucket,
            cid='multiple',
            name=f'{i:04}',
            conversation_ids=json.dumps(names),
            final_conversation_ids=json.dumps(names),
            final_conversation_ids_uncertain='true',
        )
        for cid in names:
            mark_of(plane, cid).set(
                {'created_at': jobs._now(), 'recording_claimants': [], tombstones.ERASES_VOICE_SAMPLES: True}
            )
    for i in range(16):
        jobs.owe_originals(plane.uid, f'a{i}', 'shared')


def test_review_time_and_minimum_across_dispatcher_passes(plane, bucket, sent, monkeypatch):
    _uncertain(plane, bucket)
    count = metrics.UNCERTAIN_FILES.labels('reviewed')._value
    now = jobs._now()

    def review(day, seconds):
        elapsed = 0.0

        def delayed(call):
            def run(*args, **kwargs):
                nonlocal elapsed
                elapsed += seconds
                return call(*args, **kwargs)

            return run

        with monkeypatch.context() as patch:
            patch.setattr(audio_purge, 'time', SimpleNamespace(monotonic=lambda: elapsed))
            patch.setattr(document.DocumentReference, 'get', delayed(document.DocumentReference.get))
            patch.setattr(query.Query, 'stream', delayed(query.Query.stream))
            follow.revisit_shared(plane.client, now + timedelta(days=day))
        return _result(sent)

    assert review(0, 0.1) == 'incomplete'
    assert 0 < count.get() < 32
    assert _result(sent) == 'incomplete'
    jobs.owe_originals('another', 'owner', 'open')
    late = jobs.originals_ref(plane.client, 'another', 'owner')
    late.update({'original_overdue_at': now - timedelta(minutes=1)})
    assert _result(sent) == 'overdue'
    late.delete()
    assert review(1, 0.01) == 'clear'
    assert count.get() == 32
    assert review(2, 0.1) == 'incomplete'
    assert count.get() == 32
    assert review(3, 0.01) == 'clear'
    assert count.get() == 32


def test_read_limit_keeps_progress_through_the_next_page(plane, bucket, sent, monkeypatch):
    for index in range(4):
        cid = f'a{index}'
        mark_of(plane, cid).set(
            {'created_at': jobs._now(), 'recording_claimants': [], tombstones.ERASES_VOICE_SAMPLES: True}
        )
        original(
            plane,
            bucket,
            cid='unknown',
            name=str(index),
            final_conversation_ids=json.dumps([cid]),
            final_conversation_ids_uncertain='true',
        )
        jobs.owe_originals(plane.uid, cid, 'shared')
    monkeypatch.setattr(audio_purge, '_REVIEW_FILES', 2)
    count = metrics.UNCERTAIN_FILES.labels('reviewed')._value
    charge = audio_purge._ReviewBudget()
    charge.left = 50
    now = jobs._now()
    with monkeypatch.context() as patch:
        patch.setattr(audio_purge, '_ReviewBudget', lambda: charge)
        follow.revisit_shared(plane.client, now)
    assert _result(sent) == 'incomplete' and count.get() == 1
    follow.revisit_shared(plane.client, now + timedelta(days=1))
    assert _result(sent) == 'incomplete' and count.get() == 3
    follow.revisit_shared(plane.client, now + timedelta(days=2))
    assert _result(sent) == 'incomplete' and count.get() == 4
    follow.revisit_shared(plane.client, now + timedelta(days=3))
    assert _result(sent) == 'clear' and count.get() == 4


def test_a_failed_generation_delete_marks_the_review_before_raising(plane, bucket, monkeypatch):
    jobs.owe_originals(plane.uid, 'c', 'shared')
    original(plane, bucket)
    monkeypatch.setattr(audio_purge, '_is_needed_by', lambda *a, **k: False)

    def fail(*args, **kwargs):
        raise RuntimeError('generation unavailable')

    monkeypatch.setattr(audio_purge, 'delete_generation', fail)
    rows = jobs.shared_originals(plane.uid)
    with pytest.raises(RuntimeError, match='generation unavailable'):
        audio_purge.delete_linked_originals(bucket, plane.uid, None, real_gcs=True, review=rows)
    assert rows['c'].reference.get().get('review_failed')


def test_local_review_resumes_by_object_name_after_deletion(plane, bucket, monkeypatch):
    monkeypatch.setattr(audio_purge, '_REVIEW_FILES', 1)
    nested = original(plane, bucket, name='a/z')
    first = original(plane, bucket, name='a-b')
    tokens = {}
    page = audio_purge._original_page(bucket, 'raw-mobile-batch', plane.uid, {}, tokens)
    assert [item.name for item in page] == [first.name]
    assert tokens == {'local:raw-mobile-batch': first.name}
    assert int(tokens.get('raw-mobile-batch', 0)) == 0  # R2 restarts the prefix.
    first.delete()
    old = {'raw-mobile-batch': '1'}
    assert audio_purge._original_page(bucket, 'raw-mobile-batch', plane.uid, old, {})[0].name == nested.name
    page = audio_purge._original_page(bucket, 'raw-mobile-batch', plane.uid, tokens, {})
    assert [item.name for item in page] == [nested.name]
