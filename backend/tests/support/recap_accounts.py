"""A synthetic account with a daily recap, in every state a source conversation of it can be in."""

import asyncio
import os
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from google.cloud.firestore_v1.aggregation import AggregationQuery

from database import _client
from routers import developer, users
from utils import notifications as push, webhooks
from utils.mcp_server.errors import ToolExecutionError
from utils.mcp_server.handlers import other as mcp
from utils.other import notifications as recap_job
from utils.retrieval.tools import daily_recap_tools

DAY = '2026-12-20'
# What a recap says about the conversation that is still there, and about the one that is gone.
KEPT, GONE = 'Synthetic kept', 'Synthetic gone'
MERGED_BY_HAND = {'external_data': {'merge_metadata': {'source_conversation_ids': ['source']}}}


MERGED_EARLIER = {
    'external_data': {'merge_metadata': {'source_conversation_ids': ['hop'], 'earlier_source_ids': ['source']}}
}


def merge_job(**changes):
    """The job of a merge by hand. Jobs of all accounts are in one collection."""
    job = {
        'uid': 'synthetic-owner',
        'kind': 'conversation_merge',
        'phase': 'source_cleanup',
        'status': 'completed',
        'conversation_ids': ['source', 'another'],
        'merge_target_id': 'other',
        **changes,
    }
    return {'/conversation_finalization_jobs/merge': job}


def merged_times(hops):
    """The source was merged this many times, one after another. The last conversation is there."""
    names = ['source', *(f'hop-{n}' for n in range(1, hops)), 'last']
    pairs = zip(names, names[1:])
    merged = {f'conversations/{name}': {'deleted': True, 'sync_merged_into': into} for name, into in pairs}
    return {**merged, 'conversations/last': {}}


# What only the owner's delete puts on a marker. It can come after a merge that left one.
BY_THE_OWNER = [
    {'owner_deleted': True},
    {'deleted': True},
    {'erases_voice_samples': True},
    {'erasure_armed': True},
    {'legal_hold_deferred': True},
    {'kept_by_merge': False},
]
MADE_OF_A_RECORDING = {'conversations/source': {'v3_recording_ids': ['recording']}}
MADE_BY_SYNC = {'conversations/source': {'sync_merged_from': ['donor']}}
DELETED = {
    'marker': {'conversations/source': {}, 'deleted_conversations/source': {}},
    'marked as deleted, no marker': {'conversations/source': {'deleted': True}},
    'its recording was deleted': {**MADE_OF_A_RECORDING, 'deleted_conversations/recording': {}},
    'its recording is marked as deleted, no marker': {
        **MADE_OF_A_RECORDING,
        'conversations/recording': {'deleted': True},
    },
    'a deleted one was merged into it by sync': {**MADE_BY_SYNC, 'deleted_conversations/donor': {}},
    'a deleted one was merged into it by hand': {
        'conversations/source': {'external_data': {'merge_metadata': {'source_conversation_ids': ['donor']}}},
        'deleted_conversations/donor': {},
    },
    'merged into one whose recording was deleted': {
        'conversations/source': {'deleted': True, 'sync_merged_into': 'other'},
        'conversations/other': {'sync_merged_from': ['source'], 'v3_recording_ids': ['recording']},
        'deleted_conversations/recording': {},
    },
    'removed by a merge into a deleted one': {
        'deleted_conversations/source': {'kept_by_merge': True},
        'deleted_conversations/other': {'merged_source_ids': ['source']},
    },
    'merged into a deleted one': {
        'conversations/source': {'deleted': True, 'sync_merged_into': 'other'},
        'conversations/other': {},
        'deleted_conversations/other': {},
    },
    'merged by hand into a deleted one': {'conversations/other': MERGED_BY_HAND, 'deleted_conversations/other': {}},
    'merged by hand twice into a deleted one': {
        'conversations/other': MERGED_EARLIER,
        'deleted_conversations/other': {},
    },
    'merged by hand into a deleted one that is removed': {
        'deleted_conversations/other': {'merged_source_ids': ['source']}
    },
    'merged by hand into a deleted one that only the job names': {**merge_job(), 'deleted_conversations/other': {}},
    'merged by hand, its clean-up gave up, then deleted': {
        **merge_job(status='dead_letter'),
        'deleted_conversations/other': {},
    },
    'merged by the server into a deleted one': {
        'deleted_conversations/source': {'sync_merged_into': 'other'},
        'deleted_conversations/other': {},
    },
    'merged by the server into a missing one': {'deleted_conversations/source': {'sync_merged_into': 'other'}},
    'merged by the server into one that went on into a missing one': {
        'deleted_conversations/source': {'sync_merged_into': 'other'},
        'conversations/other': {'sync_merged_into': 'nowhere'},
    },
    'merged by the server in a circle': {
        'deleted_conversations/source': {'sync_merged_into': 'other'},
        'deleted_conversations/other': {'sync_merged_into': 'source'},
    },
    'merged by the server, then deleted by its owner': {
        'deleted_conversations/source': {'sync_merged_into': 'other', 'owner_deleted': True},
        'conversations/other': {},
    },
    'removed by a merge, then deleted by its owner': {
        'deleted_conversations/source': {'kept_by_merge': True, 'owner_deleted': True},
        'conversations/other': MERGED_BY_HAND,
    },
    'one that was merged into it, then deleted by its owner': {
        **MADE_BY_SYNC,
        'deleted_conversations/donor': {'sync_merged_into': 'source', 'owner_deleted': True},
    },
    'its marker is broken': {'conversations/source': {}, 'deleted_conversations/source': {'sync_merged_into': 7}},
    'the marker of one that was merged into it is broken': {
        **MADE_BY_SYNC,
        'deleted_conversations/donor': {'sync_merged_into': {'to': 'source'}},
    },
    'its marker keeps in an unknown way': {'deleted_conversations/source': {'kept_by_merge': 'yes'}},
    'its marker keeps in an unknown way, and one lists it': {
        'deleted_conversations/source': {'kept_by_merge': 'yes'},
        'conversations/other': MERGED_BY_HAND,
    },
    'its marker keeps in an unknown way and names a place': {
        'deleted_conversations/source': {'kept_by_merge': 'yes', 'sync_merged_into': 'other'},
        'conversations/other': {},
    },
    'its marker is that of another conversation': {
        'deleted_conversations/source': {'conversation_id': 'live', 'sync_merged_into': 'other'},
        'conversations/other': {},
    },
    'the marker of one that was merged into it is that of another conversation': {
        **MADE_BY_SYNC,
        'deleted_conversations/donor': {'conversation_id': 'live', 'sync_merged_into': 'source'},
    },
    'deleted after a merge into a hidden one': {
        'deleted_conversations/source': {'sync_merged_into': 'other'},
        'conversations/other': {'deleted': True},
    },
}
MISSING = {
    'record missing': {},
    'taken back by the server': {'conversations/source': {'deleted': True, 'v3_rederive_live_undone': 'run'}},
    'removed by a merge, nobody says which': {'deleted_conversations/source': {'kept_by_merge': True}},
    'merged into a missing one': {'conversations/source': {'deleted': True, 'sync_merged_into': 'other'}},
    'merged in a circle': {
        'conversations/source': {'deleted': True, 'sync_merged_into': 'other'},
        'conversations/other': {'deleted': True, 'sync_merged_into': 'source'},
    },
    'merged into itself': {'conversations/source': {'deleted': True, 'sync_merged_into': 'source'}},
    'merged too many times to follow': merged_times(17),
    'merged into nothing that can be read': {'conversations/source': {'deleted': True, 'sync_merged_into': 'a/b'}},
    'merged by hand and undone': {**merge_job(phase='rolled_back'), 'deleted_conversations/other': {}},
    'merged by hand, not finished': {
        **merge_job(phase='survivor_commit', status='leased'),
        'deleted_conversations/other': {},
    },
    'merged by hand in another account': {**merge_job(uid='someone-else'), 'deleted_conversations/other': {}},
    'another job names it': {**merge_job(kind='finalize'), 'deleted_conversations/other': {}},
    # From before a second merge kept the list of the first: nothing leads to the words any more.
    'merged by hand twice, long ago': {
        'conversations/other': {'external_data': {'merge_metadata': {'source_conversation_ids': ['hop']}}}
    },
    'only in another account': {'!conversations/source': {}},
}
THERE = {
    'made of stored recordings': {
        'conversations/source': {'v3_recording_ids': ['recording'], 'sync_merged_from': ['donor']},
        'conversations/recording': {},
        'conversations/donor': {'deleted': True, 'sync_merged_into': 'source'},
    },
    'removed by a merge': {
        'deleted_conversations/source': {'kept_by_merge': True},
        'conversations/other': MERGED_BY_HAND,
    },
    'merged as often as a merge is followed': merged_times(16),
    'stored': {'conversations/source': {}},
    'merged': {'conversations/source': {'deleted': True, 'sync_merged_into': 'other'}, 'conversations/other': {}},
    'merged by hand': {'conversations/other': MERGED_BY_HAND},
    'merged by hand twice': {'conversations/other': MERGED_EARLIER},
    'merged by hand, only the job names it': {**merge_job(), 'conversations/other': {}},
    'merged by the server': {
        'deleted_conversations/source': {'sync_merged_into': 'other'},
        'conversations/other': {},
    },
    'its marker and its row name two places': {
        'conversations/source': {'deleted': True, 'sync_merged_into': 'other'},
        'deleted_conversations/source': {'sync_merged_into': 'live'},
        'conversations/other': {},
    },
    'merged in every way, one after another': {
        'conversations/hop-1': {'deleted': True, 'sync_merged_into': 'hop-2', **MERGED_BY_HAND},
        'deleted_conversations/hop-2': {'sync_merged_into': 'other'},
        'conversations/other': {},
    },
}
STATES = {**DELETED, **MISSING, **THERE}
# In these states its owner gets a recap without the parts of the source.
HIDDEN = DELETED
# Where everybody else gets the whole recap. Every source is stored, or a merge by sync took its words to a stored one.
SENT = [
    'made of stored recordings',
    'stored',
    'merged',
    'merged as often as a merge is followed',
    'merged too many times to follow',
]
# Where a marker doesn't say what became of the words, everybody else is told to try again.
UNCLEAR = {
    'its marker is broken': ['broken'],
    'the marker of one that was merged into it is broken': ['broken'],
    'its marker keeps in an unknown way': ['broken'],
    'its marker keeps in an unknown way, and one lists it': ['broken'],
    'its marker keeps in an unknown way and names a place': ['broken'],
    'its marker is that of another conversation': ['broken'],
    'the marker of one that was merged into it is that of another conversation': ['broken'],
    'its marker and its row name two places': ['two_places'],
    'merged by the server in a circle': ['circle'],
}
# So many deletions that every source is looked up, instead of asking where these lead.
MANY_DELETIONS = {f'deleted_conversations/unrelated-{n}': {} for n in range(20)}
OWNER_PATHS = ('list', 'detail', 'search', 'create', 'chat')


def entries(text, *sources):
    """One entry per list of a recap, all from these conversations."""
    one = {'conversation_id': sources[0]}
    return {
        'highlights': [{'topic': text, 'summary': text, 'conversation_ids': list(sources)}],
        'action_items': [{'description': text, 'source_conversation_id': sources[0]}],
        'unresolved_questions': [{'question': text, **one}],
        'decisions_made': [{'decision': text, **one}],
        'knowledge_nuggets': [{'insight': text, **one}],
        'locations': [{'latitude': 0.0, 'longitude': 0.0, 'address': text, **one}],
        'conversation_refs': [{'id': sources[0], 'title': text, 'duration_seconds': 600}],
    }


LIVE, OTHER = entries(KEPT, 'live'), entries(GONE, 'source', 'live')
MIXED = {
    **{field: LIVE[field] + OTHER[field] for field in LIVE},
    'headline': GONE,
    'overview': GONE,
    'day_emoji': '🎯',
    'memories_learned': [{'memory_id': 'memory', 'content': GONE}],
    'stats': {'total_conversations': 2, 'memories_created': 1, 'action_items_count': 2, 'watching_minutes': 7},
    'a_field_added_later': GONE,
}


class Account:
    def __init__(self, client, uid):
        self.client, self.uid = client, uid
        self.user = client.collection('users').document(uid)

    def put(self, rows, *, merge=False):
        for path, row in rows.items():
            if path[0] == '/':
                self.client.document(path[1:]).set(row)
                continue
            owner = self.client.collection('users').document('someone-else') if path[0] == '!' else self.user
            collection, key = path.lstrip('!').split('/')
            document = owner.collection(collection).document(key)
            document.delete() if row is None else document.set({'id': key, **row}, merge=merge)

    def recap(self, key='recap', date=DAY, **fields):
        row = {
            'id': key,
            'date': date,
            'visibility': 'shared',
            'created_at': f'{date}T20:00:00+00:00',
            **(fields or MIXED),
        }
        self.user.collection('daily_summaries').document(key).set(row)
        return row


def _wait_for_a_slow_emulator(client):
    """The 2 s read limits are for production. On a busy test machine they would answer for the code."""
    api = client._firestore_api
    for name in ('run_query', 'batch_get_documents'):
        read = getattr(api, name)
        setattr(api, name, lambda *args, _read=read, **kwargs: _read(*args, **{**kwargs, 'timeout': 30}))


@pytest.fixture
def account(monkeypatch):
    if not os.getenv('FIRESTORE_EMULATOR_HOST', '').startswith(('127.0.0.1:', 'localhost:')):
        pytest.skip('loopback emulator required; no cloud fallback')
    client = firestore.Client(project=f'demo-recap-{uuid4().hex[:8]}', credentials=AnonymousCredentials())
    _wait_for_a_slow_emulator(client)
    monkeypatch.setattr(_client, '_firestore_client', client)
    monkeypatch.setattr(_client, '_data_plane_firestore_client', client)
    owner = Account(client, 'synthetic-owner')
    owner.user.set({'time_zone': 'UTC'})
    owner.put({'conversations/live': {}})
    monkeypatch.setattr(users, 'get_daily_summary_uid', lambda _key: owner.uid)
    monkeypatch.setattr(users, 'store_daily_summary_to_uid', MagicMock())
    monkeypatch.setattr(users, 'remove_daily_summary_to_uid', MagicMock())
    monkeypatch.setattr(users, 'enforce_chat_quota', MagicMock())
    monkeypatch.setattr(developer.polling_cache, 'negative_key', lambda *a: None)
    monkeypatch.setattr(developer, '_audit_developer_read', MagicMock())
    monkeypatch.setattr(developer, 'redact_developer_summaries', lambda rows, *a: rows)
    monkeypatch.setattr(mcp, '_mcp_can_read_memories', lambda _auth: False)
    return owner


@pytest.fixture
def billed(account, monkeypatch):
    """How many documents Firestore charges for: each one found, at least one per query, one per count."""
    out = SimpleNamespace(reads=0)

    def counted(owner, name, cost):
        real = getattr(owner, name)

        def read(self, *args, **options):
            answer = list(real(self, *args, **options))
            out.reads += cost(answer)
            return answer

        monkeypatch.setattr(owner, name, read)

    counted(firestore.Query, 'stream', lambda docs: max(1, len(docs)))
    counted(firestore.Client, 'get_all', len)
    counted(AggregationQuery, 'get', lambda _answer: 1)
    return out


@pytest.fixture
def http(account):
    app = FastAPI()
    app.include_router(users.router)
    app.include_router(developer.router)
    key = SimpleNamespace(uid=account.uid, scopes=[], app_id=None, key_id=None)
    app.dependency_overrides[users.auth.get_current_user_uid] = lambda: account.uid
    app.dependency_overrides[developer.get_auth_with_conversations_read] = lambda: key
    app.dependency_overrides[developer.get_auth_with_conversation_detail_read] = lambda: key
    return TestClient(app, raise_server_exceptions=False)


def chat(account):
    return daily_recap_tools.get_daily_recaps_tool.func(
        start_date=DAY, end_date=DAY, config={'configurable': {'user_id': account.uid}}
    )


def tool(account, days):
    try:
        return str(mcp.get_daily_summaries(account.uid, days))
    except ToolExecutionError as error:
        return str(error)


def reads(account, http):
    """What each path that shows a recap answers. All but ``OWNER_PATHS`` hand it to somebody else's program."""
    get = lambda path: http.get(path).text
    return {
        'list': get('/v1/users/daily-summaries'),
        'detail': get('/v1/users/daily-summaries/recap'),
        'search': get('/v1/users/daily-summaries/search?query=synthetic'),
        'create': http.post('/v1/users/daily-summaries', json={'date': DAY}).text,
        'developer list': get('/v1/dev/user/daily-summaries'),
        'developer detail': get('/v1/dev/user/daily-summaries/recap'),
        'mcp by day': tool(account, {'start_date': DAY, 'end_date': DAY}),
        'mcp page': tool(account, {}),
        'chat': chat(account),
    }


@pytest.fixture
def sent(account, monkeypatch):
    """What reaches the phone and the owner's webhook."""
    out = SimpleNamespace(pushes=[], posts=[], kept=MagicMock(), before_post=lambda: None)

    def deliver(messages):
        out.pushes.append(messages)
        return SimpleNamespace(responses=[SimpleNamespace(success=True) for _ in messages])

    monkeypatch.setattr(push, '_send_messages', deliver)

    class Receiver:
        async def post(self, url, **options):
            out.posts.append(options['json'])
            out.before_post()
            return httpx.Response(out.status)

    out.status = 200
    breaker = MagicMock()
    breaker.allow_request.return_value = True
    outside = {
        'user_webhook_status_db': lambda *_a: True,
        'get_user_webhook_db': lambda *_a: 'https://receiver.example.test/hook',
        'get_webhook_circuit_breaker': lambda _url: breaker,
        'get_pinned_delivery_client': Receiver,
        'safe_request_targets': lambda url: [(url, {'headers': {}, 'extensions': {}})],
        'record_dev_webhook_success': MagicMock(),
        'record_dev_webhook_failure': MagicMock(return_value=False),
        'enqueue_dev_webhook_dlq': out.kept,
    }
    for name, stand_in in outside.items():
        monkeypatch.setattr(webhooks, name, stand_in)
    monkeypatch.setenv('DEV_WEBHOOK_RETRY_DELAYS', '0')
    return out


def deliver(account, row):
    try:
        recap_job._deliver_current_day_summary(account.uid, DAY, row, ['token'])
    except RuntimeError:
        pass  # nothing was sent; the job writes the day again
    asyncio.run(webhooks.day_summary_webhook(account.uid, str(row), row))
