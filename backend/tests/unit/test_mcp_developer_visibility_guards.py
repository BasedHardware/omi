"""A withheld card may neither authorize a write nor interrupt an unrelated search."""

from unittest.mock import Mock

import pytest

from routers import developer
from tests.unit.test_mcp_developer_deleted_pieces import (  # noqa: F401 -- shared synthetic store and clients
    BY_TITLE,
    DEV,
    SPEECH,
    _add,
    _claim,
    _cut,
    _newer,
    _source,
    _store,
    client,
    read,
    store,
    UID,
)
from utils.conversations import media_disclosure
from utils.mcp_server.handlers import conversations as handlers


def test_incomplete_neighbor_check_is_retryable(store, monkeypatch):
    row = _add(store, 'card', sources=['source'], is_locked=True)
    _source(store, 'source', [_claim('neighbor', 0, 1), _claim('card', 1)])
    original = media_disclosure._ids
    monkeypatch.setattr(media_disclosure, '_ids', lambda *a, **kw: original(*a, **kw) - {'neighbor'})
    with pytest.raises(media_disclosure.ConversationMarkersUnavailable):
        media_disclosure.visible_cards(UID, [row], owner=True)


@pytest.mark.parametrize('state', ['marker', 'erased', 'quarantine', 'cut', 'unreadable'])
@pytest.mark.parametrize('discard', [True, False])
def test_patch_checks_before_any_write(store, client, monkeypatch, state, discard):
    row = _cut(store, speech=SPEECH[:2] if state == 'cut' else SPEECH)
    if state == 'marker':
        store.tombstones.add('card')
    elif state == 'erased':
        row['v3_audio_purge_pending'] = True
    elif state == 'quarantine':
        row['pre_pairing_quarantined'] = True
    elif state == 'unreadable':
        store.broken.add('card-source')
    mutation = Mock()
    monkeypatch.setattr(developer.conversations_db, 'update_conversation_title', mutation)
    monkeypatch.setattr(developer.lifecycle_service, 'discard', mutation)
    monkeypatch.setattr(developer.lifecycle_service, 'restore_discarded', mutation)
    result = client.patch(f'{DEV}/card', json=dict(title='new', discarded=discard))
    mutation.assert_not_called()
    assert result.status_code == (503 if state == 'unreadable' else 404)


@pytest.mark.parametrize('name', BY_TITLE[:3])
def test_locked_multipart_does_not_block_other_search_results(store, read, name):
    row = _cut(store, is_locked=True)
    row['transcript_segments'] = {'format': handlers.transcript_multipart.FORMAT}
    _newer(store)
    result = read(name)
    assert result.status == 200 and 'newer' in result.cards and 'card' not in result.cards


@pytest.mark.parametrize('name', ['tool_cards', 'mcp_cards', 'dev_cards', 'dev_lines', 'dev_search', 'tool_search'])
def test_verification_and_reload_share_one_read_budget(store, read, monkeypatch, name):
    _cut(store, starred=True)
    verify = Mock(wraps=media_disclosure.visible_cards)
    reload = Mock(wraps=handlers.conversations_db.get_mcp_conversations_by_id)
    monkeypatch.setattr(media_disclosure, 'visible_cards', verify)
    monkeypatch.setattr(handlers.conversations_db, 'get_mcp_conversations_by_id', reload)
    assert read(name).status == 200
    budget = verify.call_args.kwargs.get('budget')
    assert budget is not None and budget.docs_scanned >= 3
    if name != 'dev_lines':
        assert reload.called and all(c.kwargs.get('budget') is budget for c in reload.call_args_list)


@pytest.mark.parametrize('device', [[], {}])
def test_untrusted_capture_with_invalid_device_is_hidden(device):
    assert not media_disclosure.pairing_allows(UID, dict(capture_time_trust='untrusted', device_key=device))


def test_source_batch_stops_before_exceeding_the_document_budget(store, monkeypatch):
    row = _add(store, 'card', sources=['one', 'two'])
    for rid in row['v3_recording_ids']:
        _source(store, rid, [_claim('card')])
    monkeypatch.setenv('OMI_LIST_READ_MAX_DOCUMENTS', '3')
    with pytest.raises(handlers.ToolExecutionError) as error:
        handlers._visible_cards(UID, [dict(row, transcript_segments=SPEECH)])
    assert error.value.http_status == 503 and not store.points
