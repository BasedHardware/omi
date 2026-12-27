"""The developer API's delete keeps the audio of a recording that a conversation uses, like the app's."""

from types import SimpleNamespace
from unittest.mock import MagicMock

from fastapi.testclient import TestClient
import pytest

from routers import developer
from tests.integration.test_conversation_batch_purge_emulator import plane, route  # noqa: F401
from tests.integration.test_session_audio_purge_emulator import _row, bucket  # noqa: F401
from tests.integration.test_shared_conversation_audio import RID, audio, card, share, untouched  # noqa: F401
from utils.other import storage

pytestmark = pytest.mark.integration


@pytest.mark.parametrize('kind', ['claim', 'listing', 'ended', None])
@pytest.mark.parametrize('cascade', [False, True])
def test_the_developer_delete_uses_the_same_rule(plane, route, audio, monkeypatch, kind, cascade):  # noqa: F811
    share(plane, 'claim' if kind == 'ended' else kind) if kind else card(plane, RID, recording=True, claims=[])
    seen = {'status': 'in_progress'} if kind == 'ended' else {}  # It ends after the request read it.
    before = _row(plane, RID).get().update_time
    monkeypatch.setattr(
        developer.conversations_db, 'get_conversation', lambda *_: {**_row(plane, RID).get().to_dict(), **seen}
    )
    monkeypatch.setattr(storage, 'delete_owner_prompt_embedding_cache', MagicMock())
    for name in ('delete_vector', 'delete_transcript_chunk_vectors'):
        monkeypatch.setattr(developer.vector_db, name, MagicMock())
    monkeypatch.setattr('utils.screen_frames.store.delete_conversation_screen_frames', MagicMock())
    monkeypatch.setattr('utils.memory.memory_service.MemoryService', MagicMock())
    monkeypatch.setattr('utils.memory.retraction_scope.retraction_can_be_skipped', lambda *a, **k: True)
    monkeypatch.setattr(developer, 'authorize_memory_external_default_memory_write', lambda *a, **k: MagicMock())
    monkeypatch.setattr(developer, 'get_developer_memory_default_memory_write_auth_context', MagicMock())
    monkeypatch.setattr(
        'services.conversation_frame_evidence.delete_conversation_and_frame_evidence',
        lambda _uid, cid: _row(plane, cid).delete(),
    )
    route.app.include_router(developer.router)
    auth = SimpleNamespace(uid=plane.uid, app_id='app', key_id='key', scopes=['conversations:write', 'memories:write'])
    route.app.dependency_overrides[developer.get_auth_for_conversation_delete] = lambda: auth
    with TestClient(route.app) as client:
        response = client.delete(f'/v1/dev/user/conversations/{RID}', params={'cascade': cascade})
    if kind in ('claim', 'listing'):
        assert response.status_code == 404 and audio.exists() and untouched(plane, before)
    else:
        assert response.status_code == 200, response.text
        assert not audio.exists() and not _row(plane, RID).get().exists
