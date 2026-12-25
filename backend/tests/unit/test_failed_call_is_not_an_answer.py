"""An outage must not be told to a person as an answer: "no such contact", "nothing found", "link expired"."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

import database.redis_db as redis_db
import utils.other.storage as storage
import utils.retrieval.tools.calendar_tools as calendar_tools
import utils.sync.playback as playback
import utils.wrapped.generate_2025 as wrapped
from utils.retrieval.google_transport import GoogleAPIError

UID = 'user-1'


# calendar contacts


@pytest.mark.asyncio
async def test_an_expired_token_is_refreshed_before_a_contact_is_called_missing(monkeypatch):
    used = []

    async def resolve(token, _attendee):
        used.append(token)
        if token == 'expired':
            raise GoogleAPIError(401, 'expired')
        return 'sam@example.com'

    monkeypatch.setattr(calendar_tools, 'resolve_attendee_to_email', resolve)
    monkeypatch.setattr(calendar_tools, 'refresh_google_token', AsyncMock(return_value='fresh'))

    assert await calendar_tools._resolve_attendees(UID, {}, 'expired', ['Sam']) == ('fresh', ['sam@example.com'])
    assert used == ['expired', 'fresh']


@pytest.mark.asyncio
@pytest.mark.parametrize('status', [401, 500, 503])
async def test_a_failed_contacts_search_is_not_an_unknown_contact(monkeypatch, status):
    response = SimpleNamespace(status_code=status, text='down', json=lambda: {})
    monkeypatch.setattr(
        calendar_tools, 'get_auth_client', lambda: SimpleNamespace(get=AsyncMock(return_value=response))
    )

    with pytest.raises(GoogleAPIError):
        await calendar_tools.search_google_contacts('token', 'Sam')


@pytest.mark.asyncio
async def test_no_match_in_either_search_is_still_an_unknown_contact(monkeypatch):
    response = SimpleNamespace(status_code=200, text='', json=lambda: {'results': []})
    monkeypatch.setattr(
        calendar_tools, 'get_auth_client', lambda: SimpleNamespace(get=AsyncMock(return_value=response))
    )

    assert await calendar_tools.search_google_contacts('token', 'Sam') is None


# recordings


@pytest.fixture
def two_chunks(monkeypatch):
    """Two stored chunks; the second is whatever the test says."""
    second = {}
    bucket = MagicMock()
    monkeypatch.setattr(storage, '_get_storage_client', lambda: SimpleNamespace(bucket=lambda *_a: bucket))
    monkeypatch.setattr(
        storage,
        'list_audio_chunks',
        lambda *_a, **_k: [
            {'timestamp': ts, 'path': f'chunks/{UID}/c1/{ts:.3f}.bin', 'size': 32000} for ts in (100.0, 101.0)
        ],
    )

    def download(_bucket, path, *_a, **_k):
        if '101.000' not in path:
            return b'\x01\x01' * 16000 if path.endswith('.bin') else None
        if isinstance(second['pcm'], Exception):
            raise second['pcm']
        return second['pcm']

    monkeypatch.setattr(storage, 'download_and_decode_chunk_blob', download)
    return second


def test_words_storage_did_not_return_are_not_stored_as_silence(two_chunks):
    two_chunks['pcm'] = TimeoutError('storage did not answer')
    with pytest.raises(TimeoutError):
        playback._merge_playback_sources(UID, 'c1', [100.0, 101.0], None)


def test_a_chunk_that_is_gone_still_plays_the_rest(two_chunks):
    two_chunks['pcm'] = None
    assert b'\x01\x01' * 16000 in playback._merge_playback_sources(UID, 'c1', [100.0, 101.0], None)


# year in review


def test_an_ai_outage_is_not_a_made_up_year(monkeypatch):
    monkeypatch.setattr(wrapped, '_build_conversations_context', lambda *_a, **_k: 'context')
    down = MagicMock(side_effect=TimeoutError('no reply'))
    monkeypatch.setattr(wrapped, 'get_llm', lambda *_a, **_k: SimpleNamespace(invoke=down, stream=down))
    helpers = [name for name in vars(wrapped) if name.endswith('_with_llm')]
    assert len(helpers) == 9

    for name in helpers:
        helper = getattr(wrapped, name)
        with pytest.raises(TimeoutError):
            helper([], {}) if name == '_determine_archetype_with_llm' else helper([])


# sign-in


@pytest.mark.parametrize(
    'call',
    [
        lambda: redis_db.set_auth_session('s', {}),
        lambda: redis_db.consume_auth_session('s'),
        lambda: redis_db.set_auth_code('c', 't'),
        lambda: redis_db.consume_auth_code('c'),
    ],
    ids=['save-session', 'take-session', 'save-code', 'take-code'],
)
def test_a_store_outage_is_not_an_expired_link(monkeypatch, call):
    down = MagicMock(side_effect=ConnectionError('store down'))
    monkeypatch.setattr(redis_db, 'r', SimpleNamespace(get=down, set=down, getdel=down))
    with pytest.raises(ConnectionError):
        call()
