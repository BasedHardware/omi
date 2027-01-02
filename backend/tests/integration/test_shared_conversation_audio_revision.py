"""A delete that names the revision it saw keeps a recording in use, on every road and every retry."""

from fastapi.testclient import TestClient
from google.api_core.exceptions import Aborted
from google.cloud import firestore
import pytest

from tests.integration.test_conversation_batch_purge_emulator import plane, route  # noqa: F401
from tests.integration.test_session_audio_purge_emulator import _row, bucket  # noqa: F401
from tests.integration.test_shared_conversation_audio import RID, audio, card, share, untouched  # noqa: F401

pytestmark = pytest.mark.integration
ROADS = ['cascade', 'partial', 'busy', 'held', 'held_partial']


@pytest.fixture(params=ROADS)
def road(request, route, monkeypatch):  # noqa: F811
    monkeypatch.setattr(route.routes, 'accepts_conversation_deletes', lambda: request.param == 'busy')
    monkeypatch.setattr(route.routes, '_same_account_delete_running', lambda *_: request.param == 'busy')
    monkeypatch.setattr(route.routes, '_legal_hold_defers_delete', lambda _uid: request.param.startswith('held'))
    return request.param


def answer(route, road, revision):  # noqa: F811
    headers = {'X-Omi-Expected-Updated-At': revision.isoformat()} if revision else {}
    with TestClient(route.app) as client:
        cascade = not road.endswith('partial')
        found = client.delete(f'/v1/conversations/{RID}', params={'cascade': cascade}, headers=headers)
    return found.status_code, found.headers.get('X-Omi-Delete-Outcome')


@pytest.mark.parametrize('kind', ['claim', 'listing'])
def test_the_seen_revision_is_compared_first(plane, route, audio, road, kind):  # noqa: F811
    share(plane, kind)
    seen = _row(plane, RID).get().update_time
    for _repeat in range(2):
        assert answer(route, road, seen) == (204, 'already_deleted')
        assert audio.exists() and untouched(plane, seen)
    _row(plane, RID).update({'title': 'changed'})
    current = _row(plane, RID).get().update_time
    for _repeat in range(2):
        assert answer(route, road, seen) == (412, None)
        assert audio.exists() and untouched(plane, current)


@pytest.mark.parametrize('conditional', [False, True])
@pytest.mark.parametrize('kind', ['claim', 'listing'])
def test_a_retried_transaction_asks_again(plane, route, audio, monkeypatch, road, kind, conditional):  # noqa: F811
    """A conversation starts to use the recording just before the commit, which then runs again."""
    card(plane, RID, recording=True, claims=[])
    seen = _row(plane, RID).get().update_time
    commit, current = firestore.Transaction._commit, []

    def used_at_commit(self):
        if not current and any('deleted_conversations' in write.update.name for write in self._write_pbs):
            self._rollback()  # the emulator's locks
            if kind == 'claim':
                share(plane, kind)
            else:
                card(plane, 'other', v3_recording_ids=[RID])
            current.append(_row(plane, RID).get().update_time)
            raise Aborted('another commit came first')
        return commit(self)

    monkeypatch.setattr(firestore.Transaction, '_commit', used_at_commit)
    status, outcome = answer(route, road, seen if conditional else None)
    # Only a claim changes the recording's own row, and with it the revision.
    changed = conditional and kind == 'claim'
    assert (current == [seen]) == (kind == 'listing')
    assert (status, outcome) == ((412, None) if changed else (204, 'already_deleted'))
    assert audio.exists() and untouched(plane, current[0])


def test_an_unused_recording_goes_with_the_revision_it_had(plane, route, audio):  # noqa: F811
    card(plane, RID, recording=True, claims=[])
    seen = _row(plane, RID).get().update_time
    assert answer(route, 'partial', seen)[0] == 204
    assert not audio.exists() and not _row(plane, RID).get().exists
