"""POST /v1/onboarding/seed-conversation: one fixed sample conversation, gated by client marker and flag."""

import os
from datetime import datetime, timezone

import pytest

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault(
    'ENCRYPTION_SECRET',
    'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv',
)

from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import database.onboarding_sample as sample_db  # noqa: E402
import routers.onboarding_sample as router  # noqa: E402
from database.dream_dirty import dream_writing  # noqa: E402
from database.notifications import OMI_DEVICE_SOURCES  # noqa: E402
from models.conversation import Conversation  # noqa: E402
from utils.conversations import admission  # noqa: E402
from utils.conversations import onboarding_sample as sample  # noqa: E402
from utils.omi_flags import Resolved  # noqa: E402

UID = 'synthetic-owner'
ROUTE = '/v1/onboarding/seed-conversation'
NEW_CLIENT = {'client': sample.CLIENT_MARKER}


class FakeAccount:
    """The users/{uid} claim field plus the conversations the lifecycle writer was asked to create."""

    def __init__(self, *, exists=True, flag=True):
        self.exists = exists
        self.flag = flag
        self.claim = None
        self.conversations = {}
        self.deleted = set()
        self.writes = 0
        self.dream_writing_seen = []
        self.fail_write = False

    def claim_fn(self, uid, conversation_id):
        if not self.exists:
            return None
        if self.claim:
            return False
        self.claim = {'conversation_id': conversation_id}
        return True

    def release_fn(self, uid):
        self.claim = None

    def create_completed(self, uid, data, *, idempotent=False):
        assert idempotent is True
        self.writes += 1
        self.dream_writing_seen.append(dream_writing.get())
        if self.fail_write:
            raise RuntimeError('storage down')
        if data['id'] in self.conversations:
            return False
        self.conversations[data['id']] = data
        return True

    def resolve(self, key, uid):
        assert key == 'onboarding-sample-conversation'
        return Resolved(enabled=True) if self.flag else None


@pytest.fixture
def account(monkeypatch):
    fake = FakeAccount()
    monkeypatch.setattr(sample_db, 'claim', fake.claim_fn)
    monkeypatch.setattr(sample_db, 'release', fake.release_fn)
    monkeypatch.setattr(router.lifecycle, 'create_completed_conversation', fake.create_completed)
    monkeypatch.setattr(router.omi_flags, 'resolve', fake.resolve)
    return fake


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(router.router)
    app.dependency_overrides[router.auth.get_current_user_uid] = lambda: UID
    return TestClient(app)


def test_released_build_empty_body_is_a_harmless_no_op(account, client):
    # App Store 1.0.605 and TestFlight 1.0.606 post exactly this.
    response = client.post(ROUTE, content=b'', headers={'Content-Type': 'application/json'})
    assert response.status_code == 200
    assert response.json()['created'] is False
    assert response.json()['outcome'] == 'not_requested'
    assert account.writes == 0 and account.claim is None


@pytest.mark.parametrize('body', [{}, {'client': 'other'}, {'client': None}])
def test_body_without_the_marker_creates_nothing(account, client, body):
    response = client.post(ROUTE, json=body)
    assert response.status_code == 200
    assert response.json()['outcome'] == 'not_requested'
    assert account.writes == 0


def test_flag_off_creates_nothing(account, client):
    account.flag = False
    response = client.post(ROUTE, json=NEW_CLIENT)
    assert response.json() == {'created': False, 'conversation_id': None, 'outcome': 'disabled'}
    assert account.writes == 0 and account.claim is None


def test_marker_and_flag_create_one_sample_without_waking_dream(account, client):
    response = client.post(ROUTE, json=NEW_CLIENT)
    assert response.status_code == 200
    body = response.json()
    assert body['created'] is True and body['outcome'] == 'created'
    assert body['conversation_id'] == sample.conversation_id(UID)
    assert list(account.conversations) == [sample.conversation_id(UID)]
    assert account.dream_writing_seen == [True]
    assert dream_writing.get() is False


def test_repeat_and_second_device_create_nothing_new(account, client):
    client.post(ROUTE, json=NEW_CLIENT)
    again = client.post(ROUTE, json=NEW_CLIENT).json()
    assert again == {'created': False, 'conversation_id': sample.conversation_id(UID), 'outcome': 'already_seeded'}
    assert account.writes == 1


def test_deleted_sample_is_never_recreated(account, client):
    client.post(ROUTE, json=NEW_CLIENT)
    account.conversations.clear()  # the owner deleted it; the account claim stays
    again = client.post(ROUTE, json=NEW_CLIENT).json()
    assert again['outcome'] == 'already_seeded'
    assert account.conversations == {} and account.writes == 1


def test_failed_write_releases_the_claim_so_a_retry_can_finish(account):
    account.fail_write = True
    app = FastAPI()
    app.include_router(router.router)
    app.dependency_overrides[router.auth.get_current_user_uid] = lambda: UID
    failing = TestClient(app, raise_server_exceptions=False)
    assert failing.post(ROUTE, json=NEW_CLIENT).status_code == 500
    assert account.claim is None
    account.fail_write = False
    assert failing.post(ROUTE, json=NEW_CLIENT).json()['outcome'] == 'created'


def test_missing_user_document_creates_nothing(account, client):
    account.exists = False
    assert client.post(ROUTE, json=NEW_CLIENT).json()['outcome'] == 'no_account'
    assert account.writes == 0


# --- the account claim (database layer) ---


class FakeSnapshot:
    def __init__(self, data):
        self.exists = data is not None
        self._data = data

    def to_dict(self):
        return self._data


class FakeRef:
    def __init__(self, data):
        self.data = data

    def get(self, transaction=None):
        return FakeSnapshot(self.data)


class FakeTransaction:
    def __init__(self, ref):
        self.ref = ref
        self.updates = []

    def update(self, ref, patch):
        self.updates.append(patch)
        ref.data = {**(ref.data or {}), **patch}


def _claim(ref):
    transaction = FakeTransaction(ref)
    now = datetime(2026, 12, 8, tzinfo=timezone.utc)
    return sample_db._claim.to_wrap(transaction, ref, 'cid', now), transaction


def test_claim_writes_once_then_refuses():
    ref = FakeRef({'onboarding': {'completed': True}})
    first, transaction = _claim(ref)
    assert first is True
    assert transaction.updates == [
        {sample_db.FIELD: {'conversation_id': 'cid', 'claimed_at': datetime(2026, 12, 8, tzinfo=timezone.utc)}}
    ]
    second, transaction = _claim(ref)
    assert second is False and transaction.updates == []


def test_claim_never_creates_a_user_document():
    result, transaction = _claim(FakeRef(None))
    assert result is None and transaction.updates == []


# --- the sample row ---


def _row():
    return sample.build(UID, datetime(2026, 12, 8, 12, tzinfo=timezone.utc))


def test_sample_is_a_finished_conversation_with_summary_and_one_task():
    row = _row()
    conversation = Conversation(**row)
    assert conversation.status.value == 'completed' and conversation.discarded is False
    assert conversation.source.value == 'onboarding'
    assert conversation.structured.title == sample.TITLE
    assert conversation.structured.overview == sample.OVERVIEW
    assert [item.description for item in conversation.structured.action_items] == [sample.ACTION_ITEM]
    assert len(conversation.transcript_segments) == len(sample.TRANSCRIPT)
    assert '—' not in sample.OVERVIEW + sample.TITLE + sample.ACTION_ITEM + ''.join(sample.TRANSCRIPT)


def test_sample_marker_survives_the_model_round_trip():
    row = _row()
    assert sample.is_onboarding_sample(row)
    assert sample.is_onboarding_sample(Conversation(**row))
    assert not sample.is_onboarding_sample({**row, 'external_data': None})
    assert not sample.is_onboarding_sample(None)


def test_sample_id_is_stable_per_account():
    assert sample.conversation_id(UID) == sample.conversation_id(UID)
    assert sample.conversation_id(UID) != sample.conversation_id('another-owner')
    assert _row()['id'] == sample.conversation_id(UID)


def test_sample_is_not_an_omi_recording():
    # Silent-device push and every "has an Omi recorded" check key on these sources.
    assert _row()['source'] not in OMI_DEVICE_SOURCES
    assert not _row().get('audio_files')


@pytest.mark.parametrize('consumer', ['memories', 'action_items', 'short_tasks', 'daily_summary', 'recap'])
def test_no_derived_consumer_reads_the_sample(consumer):
    row = _row()
    assert admission.blocks_personal_extraction(row, consumer)
    assert admission.blocks_personal_extraction(Conversation(**row), consumer)


def test_real_onboarding_source_rows_are_not_mistaken_for_the_sample():
    # Question-based onboarding (#3859) once stored the owner's real answers with source=onboarding.
    row = {**_row(), 'external_data': None}
    assert not sample.is_onboarding_sample(row)
