"""The response validators must not discard speech because playback metadata is broken."""

from datetime import datetime, timezone

from pydantic import TypeAdapter

from models.conversation import Conversation
from routers.conversations import SearchConversationsResponse, _compact_page
from tests.unit.test_playback_spans import FILE, PACKED


def test_damaged_audio_keeps_detail_list_search_and_home():
    shared = dict(
        created_at=datetime.now(timezone.utc),
        started_at=None,
        finished_at=None,
        structured={'title': 'present'},
        transcript_segments=[{'text': 'speech', 'is_user': True, 'start': 0, 'end': 1}],
    )
    bad = dict(shared, id='bad', audio_files=[dict(PACKED, chunk_spans='z1:bad'), dict(PACKED, recording_id='other')])
    good = dict(shared, id='good', audio_files=[PACKED])
    rows = [bad, good]
    search = SearchConversationsResponse(items=rows, total_pages=1, current_page=1, per_page=2)
    for page in (
        search.items,
        _compact_page.validate_python(rows),
        TypeAdapter(list[Conversation]).validate_python(rows),
    ):
        damaged, intact = [row.model_dump(mode='json') for row in page]
        assert damaged['audio_status'] == 'sound unavailable'
        assert damaged['transcript_segments'][0]['text'] == 'speech'
        assert [f['recording_id'] for f in damaged['audio_files']] == ['other']
        assert intact['audio_files'][0]['chunk_spans'] == FILE['chunk_spans']
        assert 'audio_status' not in intact
    assert bad['audio_files'][0]['chunk_spans'] == 'z1:bad'
