from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, Mock

import pytest

from database import conversations_v3 as store, conversations_v3_leases as leases
from routers import conversations as router
from tests.unit.test_conversations_v3_review import builder, source
from utils.conversations.v3 import service


@pytest.mark.asyncio
async def test_outline_retry_keeps_card_words_from_both_sources(builder, monkeypatch):
    commits, prompts = builder
    at = datetime.now(timezone.utc) - timedelta(minutes=25)

    def recording(rid, offset, words):
        return source(
            rid,
            started_at=at + timedelta(seconds=offset),
            finished_at=at + timedelta(seconds=offset + 10),
            transcript_segments=[dict(text=words, start=0, end=10, is_user=True)],
        )

    recordings = {
        'one': recording('one', 0, 'Bring the sandwiches to the park at noon.'),
        'two': recording('two', 11, 'I can bring a picnic blanket and a game.'),
    }

    def load(*args, **kwargs):
        return recordings, {row['id']: row for row in commits[-1][4]} if commits else {}, []

    monkeypatch.setattr(store, 'load', load)
    monkeypatch.setattr(leases, 'mark_llm_preemptible', Mock())
    monkeypatch.setattr(leases, 'require_current', Mock())
    with monkeypatch.context() as patch:
        patch.setattr(service, 'leased_work', AsyncMock(return_value='malformed JSON'))
        await service.reconcile('u')
    (failed,) = commits[0][4]
    assert failed['v3_process_failure_reason'] == 'outline'
    assert set(failed['v3_recording_ids']) == {'one', 'two'}
    for rec in recordings.values():
        rec.update(
            claims=[dict(conversation_id=failed['id'], start=rec['started_at'], end=rec['finished_at'])],
            v3_pending=False,
        )
    recordings['one']['recording'] = False
    recordings['one']['transcript_segments'].append(dict(text='Outside this card.', start=45, end=48, is_user=True))
    await router._reconcile_detail_open('u', failed['id'], retry_outline=True)
    (recovered,) = commits[1][4]
    assert recovered['id'] == failed['id'] and set(recovered['v3_recording_ids']) == {'one', 'two'}
    assert recovered['v3_process_pending'] and not recovered.get('v3_process_failure_reason')
    assert [line['text'] for line in recovered['transcript_segments']] == [
        'Bring the sandwiches to the park at noon.',
        'I can bring a picnic blanket and a game.',
    ]
    assert prompts and 'Outside this card.' not in str(prompts)
