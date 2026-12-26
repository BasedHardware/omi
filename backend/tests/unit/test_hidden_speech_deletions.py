"""What a person's own delete erases of the words that Go hid (database/hidden_speech_deletions.py).

The routes and the transactions are in tests/integration/test_hidden_speech_deletions_emulator.py.
"""

import ast
from pathlib import Path

import pytest

from database import batch_go_privacy
from database import hidden_speech_deletions as hidden

BACKEND = Path(__file__).resolve().parents[2]
LIVE = {'status': 'completed'}
GONE: dict = {}
DELETED = {'deleted': True}
MERGING = {'status': 'merging'}


def _recording(**fields):
    return {'recording': True, 'status': 'completed', **fields}


def _claims(*cids):
    return [{'conversation_id': cid} for cid in cids]


@pytest.mark.parametrize(
    'rows,erased',
    [
        ({'rec': _recording(claims=_claims('a', 'b')), 'a': DELETED, 'b': LIVE}, []),
        ({'rec': _recording(claims=_claims('a')), 'a': DELETED}, None),  # the cut is still owed
        ({'rec': _recording(claims=_claims('a', 'b')), 'a': DELETED, 'b': MERGING}, None),
        ({'rec': _recording(v3_pending=True)}, None),
        ({'rec': _recording(v3_backfill_run='run')}, None),
        ({'rec': _recording(v3_backfill_run='run', v3_backfill_deleted_copies=['a'])}, ['rec']),
        (
            {
                'rec': _recording(claims=_claims('b'), v3_backfill_run='run', v3_backfill_deleted_copies=['a']),
                'b': LIVE,
            },
            [],
        ),
        ({'rec': _recording(status='in_progress')}, None),
        ({'rec': _recording()}, ['rec']),
        ({'rec': LIVE}, []),  # a conversation of its own, and it lives
        ({'rec': DELETED}, ['rec']),
        ({}, ['rec']),
        ({'rec': {**DELETED, 'sync_merged_into': 'end'}, 'end': _recording(claims=_claims('b')), 'b': LIVE}, []),
        (
            {
                'rec': {**DELETED, 'sync_merged_into': 'end'},
                'end': _recording(sync_merged_from=['rec', 'moved']),
                'moved': {**DELETED, 'sync_merged_into': 'other'},
                'other': LIVE,
            },
            ['rec', 'end'],
        ),
    ],
)
def test_the_words_of_a_recording_wait_for_its_last_conversation(rows, erased):
    assert hidden._emptied(lambda cid: rows.get(cid, GONE), 'rec') == erased


def test_only_ids_that_workerd_accepts_are_sent():
    bad = ['', ' a', 'a/b', '.', '..', 'a\nb', 'x' * 257, None, 7]
    assert hidden._ids(['a', *bad, 'b', 'a']) == ['a', 'b']
    assert hidden._sources({'sync_merged_from': ['a', None], 'external_data': {'merge_metadata': 'broken'}}) == ['a']
    assert hidden._sources({'external_data': 'encrypted'}) == []


def _passes_by_owner(path):
    return [
        node.lineno
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, ast.Call) and any(keyword.arg == 'by_owner' for keyword in node.keywords)
    ]


def test_only_the_routes_where_a_person_deletes_give_the_command():
    """A merge, a clean-up or a missing conversation must not erase the words. It takes a deliberate change here."""
    callers = {
        str(path.relative_to(BACKEND)): len(lines)
        for folder in ('database', 'jobs', 'routers', 'scripts', 'services', 'utils')
        for path in sorted((BACKEND / folder).rglob('*.py'))
        if 'by_owner=' in path.read_text() and (lines := _passes_by_owner(path))
    }
    assert callers == {'routers/conversations.py': 4, 'routers/developer.py': 2}


@pytest.mark.parametrize('failure', [None, RuntimeError('unavailable')])
def test_the_command_that_workerd_gets(monkeypatch, failure):
    sent = []

    def send(target, body, *, read_timeout):
        sent.append((target, body))
        if failure:
            raise failure

    monkeypatch.setattr(batch_go_privacy, '_send', send)
    monkeypatch.delenv('BATCH_GO_PRIVACY_PUSH_ENABLED', raising=False)
    monkeypatch.delenv('GO_BATCH_WORKERD_URL', raising=False)
    assert batch_go_privacy.push_hidden_speech_deletion('u', ['c']) is False and sent == []
    monkeypatch.setenv('GO_BATCH_WORKERD_URL', 'https://fixture.invalid')
    monkeypatch.setenv('GO_BATCH_WORKERD_AUDIENCE', 'fixture-audience')
    assert batch_go_privacy.push_hidden_speech_deletion('u', ['c']) is (failure is None)
    assert sent == [
        (
            ('https://fixture.invalid/internal/batch/privacy/hidden-delete', 'fixture-audience'),
            {'uid': 'u', 'conversation_ids': ['c']},
        )
    ]


def test_the_erasure_loop_sends_it_also_when_a_notice_fails(monkeypatch):
    from database import go_conversation_purge
    from tests.unit.test_fsr_s2_singleton_loops import _main_loop_functions

    def unavailable():
        raise RuntimeError('unavailable')

    ran = []
    monkeypatch.setattr(go_conversation_purge, 'reconcile', unavailable)
    monkeypatch.setattr(hidden, 'reconcile', lambda: ran.append('hidden'))
    main = _main_loop_functions()
    main.update(
        reconcile_audio_purges=unavailable,
        reconcile_conversation_batch_purges=lambda: {'dispatched': 1},
        is_conversation_batch_purge_dispatch_configured=lambda: False,
    )
    assert main['_reconcile_batch_erasure']() == {'dispatched': 1}
    assert ran == ['hidden']
