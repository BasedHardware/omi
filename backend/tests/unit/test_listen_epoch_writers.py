"""The listen epoch writer inventory is complete and enforced (SCA-6366)."""

import ast

import pytest

from scripts.check_listen_epoch_writers import (
    BUMP,
    INVENTORY,
    NOT_LIVE,
    REPO_ROOT,
    Writer,
    all_units,
    candidates,
    scan,
    violations,
)


def _units(source, path='backend/database/x.py'):
    tree = ast.parse(source)
    return {f'{path}::{node.name}': node for node in tree.body if isinstance(node, ast.FunctionDef)}


# The whole-tree scan also runs on every backend change as checks-manifest listen-epoch-writer-inventory.
@pytest.mark.slow
def test_every_conversation_writer_in_the_tree_is_classified_and_bumps_where_required():
    found, units = scan()
    assert violations(found, units, INVENTORY) == []
    assert sum(writer.kind == BUMP for writer in INVENTORY.values()) >= 20


def test_an_unclassified_status_writer_fails():
    source = "def end(uid, cid):\n    ref = db.collection('conversations').document(cid)\n    ref.update({'status': 'processing'})\n"
    found = candidates(source, 'backend/database/x.py')
    errors = violations(found, _units(source), {})
    assert errors == [
        'backend/database/x.py::end: unclassified conversation writer; add it to INVENTORY as bump or not_live'
    ]


def test_a_producer_token_writer_addressed_by_constant_is_found():
    source = "def take(tx, ref):\n    tx.update(ref, {config.FIELD: {'token': 't'}})\n    listen_reconnect\n"
    assert list(candidates(source, 'backend/database/x.py')) == ['backend/database/x.py::take']


@pytest.mark.parametrize('field, expected', [('status', ['backend/database/x.py::end']), ('notes', [])])
def test_transaction_update_classifies_watched_fields_merged_into_local_payload(field, expected):
    source = f"""
def _completion_fields(closed):
    if closed:
        return {{{field!r}: 'completed'}}
    return {{}}

def end(conversation_ref, client, closed):
    def _commit(transaction):
        updates: dict = {{'last_update': 1}}
        updates.update(_completion_fields(closed))
        transaction.update(conversation_ref, updates)

    return _commit(client.transaction())
"""
    assert list(candidates(source, 'backend/database/x.py')) == expected


def test_a_conversation_delete_is_found():
    source = "def drop(uid, cid):\n    conversation_ref = make(uid, cid)\n    conversation_ref.delete()\n"
    assert list(candidates(source, 'backend/database/x.py')) == ['backend/database/x.py::drop']


def test_a_bump_entry_whose_owner_does_not_bump_fails():
    source = "def end(uid, cid):\n    ref = db.collection('conversations').document(cid)\n    ref.update({'status': 'processing'})\n"
    found = candidates(source, 'backend/database/x.py')
    errors = violations(found, _units(source), {'backend/database/x.py::end': Writer(BUMP, 'live End')})
    assert errors == [
        'backend/database/x.py::end: bump owner backend/database/x.py::end does not call bump_conversation_epoch(s)'
    ]


def test_a_bumped_writer_passes():
    source = (
        "def end(uid, cid):\n    ref = db.collection('conversations').document(cid)\n"
        "    with bump_conversation_epoch(uid, cid, writer=W):\n        ref.update({'status': 'processing'})\n"
    )
    found = candidates(source, 'backend/database/x.py')
    assert violations(found, _units(source), {'backend/database/x.py::end': Writer(BUMP, 'live End')}) == []


def test_stale_and_unexplained_entries_fail():
    errors = violations(
        {'backend/database/x.py::a': ast.parse('def a(): pass').body[0]},
        {},
        {'backend/database/x.py::a': Writer(NOT_LIVE, ' '), 'backend/database/x.py::gone': Writer(NOT_LIVE, 'moved')},
    )
    assert 'backend/database/x.py::a: entry needs kind bump|not_live and a reason' in errors
    assert 'backend/database/x.py::gone: stale INVENTORY entry; the writer moved or no longer matches' in errors


def test_the_scan_covers_the_listen_writers():
    units = all_units(
        [
            REPO_ROOT / 'backend/database/listen_batch_reconnect.py',
            REPO_ROOT / 'backend/database/conversations.py',
            REPO_ROOT / 'backend/database/conversation_finalization_jobs.py',
        ]
    )
    for key in (
        'backend/database/listen_batch_reconnect.py::claim',
        'backend/database/conversations.py::delete_conversation',
        'backend/database/conversation_finalization_jobs.py::create_or_get_finalization_intent',
    ):
        assert key in units
    assert INVENTORY['backend/database/listen_batch_reconnect.py::claim'].kind == BUMP
    assert INVENTORY['backend/database/listen_batch_reconnect.py::renew'].kind == NOT_LIVE
