"""update_conversation drops an already-dirty Home receipt only on a write fenced on its read."""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from google.api_core.exceptions import FailedPrecondition, NotFound

import database.conversations as conversations_db
from database import home_feed_writer

PATH = 'users/u/conversations/c'
READ_AT = object()
DIRTY = uuid4().hex


class _Ref:
    path = PATH

    def __init__(self, row, *, fail=()):
        self.row, self.fail, self.calls = row, list(fail), []

    def get(self):
        return SimpleNamespace(exists=True, to_dict=lambda: dict(self.row), update_time=READ_AT)

    def update(self, data, option=None):
        self.calls.append((dict(data), option, home_feed_writer._FENCED_KNOWN_DIRTY.get()))
        if self.fail:
            raise self.fail.pop(0)


@pytest.fixture(autouse=True)
def client(monkeypatch):
    monkeypatch.delenv('HOME_RECEIPT_KNOWN_DIRTY_SKIP', raising=False)
    monkeypatch.setattr(
        conversations_db,
        'get_firestore_client',
        lambda: SimpleNamespace(write_option=lambda last_update_time: ('fence', last_update_time)),
    )


def _once(ref):
    return conversations_db._update_conversation_once(
        'u',
        'c',
        ref,
        {'user_title': 'New title'},
        record_owner_out=None,
        expected_audio_files=None,
        only_if_folder_unassigned=False,
    )


def test_dirty_receipt_write_is_fenced_on_the_read_and_names_its_conversation():
    ref = _Ref({'user_title': 'Old', 'home_source_version': DIRTY})
    assert _once(ref) is not None
    [(data, option, hinted)] = ref.calls
    assert data['user_title'] == 'New title'
    assert option == ('fence', READ_AT)
    assert hinted == {PATH}
    assert home_feed_writer._FENCED_KNOWN_DIRTY.get() == frozenset()


@pytest.mark.parametrize(
    'row',
    [
        {'user_title': 'Old'},
        {'user_title': 'Old', 'home_source_version': DIRTY, 'home_prepared_source_version': DIRTY},
    ],
)
def test_receipt_not_proven_dirty_keeps_the_plain_unfenced_write(row):
    ref = _Ref(row)
    assert _once(ref) is not None
    assert [(option, hinted) for _, option, hinted in ref.calls] == [(None, frozenset())]


def test_switch_off_keeps_the_plain_unfenced_write(monkeypatch):
    monkeypatch.setenv('HOME_RECEIPT_KNOWN_DIRTY_SKIP', 'off')
    ref = _Ref({'user_title': 'Old', 'home_source_version': DIRTY})
    assert _once(ref) is not None
    assert [(option, hinted) for _, option, hinted in ref.calls] == [(None, frozenset())]


def test_a_race_on_the_receipt_fence_writes_exactly_as_before():
    ref = _Ref({'user_title': 'Old', 'home_source_version': DIRTY}, fail=[FailedPrecondition('moved')])
    assert _once(ref) is not None
    assert [(option, hinted) for _, option, hinted in ref.calls] == [(('fence', READ_AT), {PATH}), (None, frozenset())]
    assert ref.calls[0][0] == ref.calls[1][0]


def test_a_delete_after_the_receipt_fence_race_reports_the_gone_owner():
    ref = _Ref(
        {'user_title': 'Old', 'home_source_version': DIRTY},
        fail=[FailedPrecondition('moved'), NotFound('gone')],
    )
    assert _once(ref) is None
