"""Sticky multilingual LID per conversation at sync intake (BATCH_LANGUAGE_DECISION_REUSE_ENABLED)."""

from copy import deepcopy
import json
from pathlib import Path
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock

from prometheus_client import REGISTRY
import pytest

from database import batch_pipeline_language_decisions as decisions_store
from database.batch_pipeline_privacy import BatchPrivacyBlocked, privacy_owner_key
from scripts.batch_pipeline_ttl import ttl_resources
from tests.unit.test_batch_admission_language import SPEECH, speaking
from tests.unit.test_batch_language_eligibility import upload
from tests.unit.test_batch_pipeline_scheduler import MemoryStore
from utils import funded_processing, stt_cap_dispatch
from utils.batch_pipeline import intake
from utils.stt.batch_language import LanguageDecision

NAMESPACE = 'batch_pipeline_dev'
COLLECTION = f'{NAMESPACE}_language_decisions'
DOC_ID = decisions_store.document_id('synthetic-owner', 'synthetic-conversation')
JA = LanguageDecision('ja', 0.97, 'audio_lid', 30.0)
ZH = LanguageDecision('zh', 0.95, 'audio_lid', 30.0)
EN = LanguageDecision('en', 0.99, 'audio_lid', 30.0)
WITH_CONTEXT = intake.with_context  # unwrapped, so a second upload in one test captures only its own units


class FakeFirestore:
    """The language-decision documents: point reads (``read``) and fenced store transactions (``record``)."""

    def __init__(self):
        self.docs: dict[tuple[str, str], dict] = {}
        self.reads = 0  # non-transactional point reads
        self.tx_reads = 0  # memo document reads inside the fenced write transaction
        self.writes: list[tuple[str, str]] = []
        self.read_error: Exception | None = None
        self.write_error: Exception | None = None
        self.collections: list[str] = []
        self.privacy_checks: list[tuple] = []
        self.refusal: str | None = None  # a BatchPrivacyReason the write fence raises
        self.before_fence = None  # runs at the fence: a purge or a concurrent upload committing first

    def collection(self, name):
        self.collections.append(name)
        return SimpleNamespace(document=lambda doc_id: FakeDocument(self, (name, doc_id)))


class FakeDocument:
    def __init__(self, db: FakeFirestore, path: tuple[str, str]):
        self.db, self.path = db, path

    def get(self, *, timeout=None, retry='default'):
        assert timeout and retry is None
        self.db.reads += 1
        if self.db.read_error is not None:
            raise self.db.read_error
        row = self.db.docs.get(self.path)
        return SimpleNamespace(exists=row is not None, to_dict=lambda: deepcopy(row))


class FencedView:
    """A batch store transaction view: privacy fence, then language-decision reads, then buffered writes."""

    def __init__(self, db: FakeFirestore, inner):
        self.db, self.inner, self.pending, self.reads = db, inner, {}, 0

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def check_privacy(self, uid, conversation_ids=(), expected_generation=None):
        assert not self.pending and not self.reads, 'the fence reads before any memo read or write'
        if self.db.before_fence is not None:
            hook, self.db.before_fence = self.db.before_fence, None
            hook()
        self.db.privacy_checks.append((uid, tuple(conversation_ids), expected_generation))
        if self.db.refusal is not None:
            raise BatchPrivacyBlocked(self.db.refusal)
        return expected_generation

    def get_existing(self, table, key):
        if table != decisions_store.TABLE:
            return self.inner.get_existing(table, key)
        self.db.tx_reads += 1
        self.reads += 1
        return deepcopy(self.db.docs.get((f'{NAMESPACE}_{table}', key)))

    def put(self, table, key, value):
        if table != decisions_store.TABLE:
            return self.inner.put(table, key, value)
        self.pending[(f'{NAMESPACE}_{table}', key)] = deepcopy(value)


class ReuseStore(MemoryStore):
    """MemoryStore whose transactions also commit language-decision documents to the fake client, atomically."""

    def __init__(self, db: FakeFirestore):
        super().__init__()
        self.namespace, self.client = NAMESPACE, db

    def run(self, body):
        views = []

        def fenced(inner):
            views.append(FencedView(self.client, inner))
            return body(views[-1])

        result = super().run(fenced)
        for path, value in views[-1].pending.items():
            self.client.writes.append(('put', path[1]))
            if self.client.write_error is not None:
                raise self.client.write_error
            self.client.docs[path] = value
        return result


def reuse_count(outcome):
    return REGISTRY.get_sample_value('omi_batch_pipeline_language_decision_reuse_total', {'outcome': outcome}) or 0.0


def detections(language, decision):
    return (
        REGISTRY.get_sample_value(
            'omi_batch_pipeline_language_detection_total', {'detected_language': language, 'decision': decision}
        )
        or 0.0
    )


def store_for(db):
    return ReuseStore(db)


def stored(language='ja', *, expires_in=timedelta(days=3), confidence=0.97, evidence='audio_lid'):
    now = datetime.now(timezone.utc)
    return {
        'language': language,
        'confidence': confidence,
        'evidence': evidence,
        'probe_seconds': 30.0,
        'recorded_at': now - timedelta(days=1),
        'expires_at': now + expires_in,
    }


@pytest.fixture(autouse=True)
def defaults(monkeypatch):
    monkeypatch.setattr(funded_processing, 'consent_allows', lambda *_: True)
    monkeypatch.setattr(stt_cap_dispatch, 'sync_allowed', lambda *a, **k: True)
    for name in (
        'BATCH_LANGUAGE_DECISION_REUSE_ENABLED',
        'BATCH_MULTILINGUAL_PROFILE_ROUTING_ENABLED',
        'BATCH_ADMISSION_LANGUAGE_EXCLUSION_ENABLED',
        'BATCH_ADMISSION_LANGUAGE_SAMPLE_ENABLED',
        'BATCH_PIPELINE_LANGUAGE_ELIGIBILITY_ENABLED',
        'BATCH_PIPELINE_LANGUAGE_INHERITANCE_ENABLED',
        'STT_PRERECORDED_LANGUAGE_GUARD_ENABLED',
    ):
        monkeypatch.delenv(name, raising=False)


async def per_unit_upload(monkeypatch, db, answers, *, unit_count=1, conversation='und'):
    """Legacy retired: an unknown multilingual upload is admitted as 'multi' and every unit is classified.

    Every unit is staged; admission itself then stops. Returns (staged, probe, contexts)."""
    contexts = []

    def capture(wav, context):
        contexts.append(context)
        return WITH_CONTEXT(wav, context)

    monkeypatch.setattr(intake, 'with_context', capture)
    monkeypatch.setattr(intake, 'admit', Mock(side_effect=RuntimeError('stop before admission')))
    answers = iter(answers)
    response, staged, probe = await upload(
        monkeypatch,
        user_language='multi',
        conversation_language=conversation,
        mode='dark',
        unit_count=unit_count,
        stop_after_staging=False,
        store=store_for(db),
        decision=lambda *a, **k: next(answers),
    )
    assert response.status_code == 503 and len(staged) == unit_count  # every unit reached staging
    return staged, probe, contexts


def proofs(contexts):
    keys = ('stt_language', 'stt_language_evidence', 'stt_language_confidence', 'stt_language_probe_seconds')
    return [{key: context[key] for key in keys} for context in contexts]


def test_fixture_decisions_route_as_named():
    assert not JA.parakeet_safe and not ZH.parakeet_safe and EN.parakeet_safe


@pytest.mark.asyncio
async def test_first_multilingual_probe_is_recorded_and_the_next_upload_reuses_it_without_a_probe(monkeypatch):
    db = FakeFirestore()
    recorded = reuse_count('recorded')
    _, first_probe, first = await per_unit_upload(monkeypatch, db, [JA])
    assert first_probe.call_count == 1 and db.reads == 1 and db.writes == [('put', DOC_ID)]
    row = db.docs[COLLECTION, DOC_ID]
    assert {key: row[key] for key in ('language', 'confidence', 'evidence', 'probe_seconds')} == {
        'language': 'ja',
        'confidence': 0.97,
        'evidence': 'audio_lid',
        'probe_seconds': 30.0,
    }
    assert row['expires_at'] - row['recorded_at'] == timedelta(days=7)
    # Erasure keys: the hashed owner key account erasure scans and the conversation id conversation erasure
    # matches (the same fields the other batch rows carry). The document id itself carries neither raw id.
    assert row['owner_key'] == privacy_owner_key('synthetic-owner')
    assert row['conversation_id'] == 'synthetic-conversation'
    assert 'synthetic' not in DOC_ID
    assert reuse_count('recorded') == recorded + 1

    reused, counted = reuse_count('reused'), detections('ja', 'multilingual')
    _, second_probe, second = await per_unit_upload(monkeypatch, db, [], unit_count=2)
    assert not second_probe.called and db.reads == 2 and len(db.writes) == 1
    # Byte-identical frozen proof to the fresh multilingual answer, for every unit.
    assert proofs(second) == proofs(first) * 2
    assert reuse_count('reused') == reused + 2 and detections('ja', 'multilingual') == counted + 2


@pytest.mark.asyncio
async def test_one_read_and_one_write_per_upload_and_later_units_reuse_the_new_record(monkeypatch):
    db = FakeFirestore()
    _, probe, contexts = await per_unit_upload(monkeypatch, db, [JA], unit_count=3)
    assert probe.call_count == 1 and db.reads == 1 and len(db.writes) == 1
    assert [proof['stt_language'] for proof in proofs(contexts)] == ['ja'] * 3


@pytest.mark.asyncio
async def test_a_parakeet_safe_answer_is_never_recorded_and_every_unit_probes_again(monkeypatch):
    db = FakeFirestore()
    _, probe, contexts = await per_unit_upload(monkeypatch, db, [EN, EN], unit_count=2)
    assert probe.call_count == 2 and db.reads == 1 and db.writes == []
    assert [proof['stt_language'] for proof in proofs(contexts)] == ['en', 'en']
    _, probe, _ = await per_unit_upload(monkeypatch, db, [EN])
    assert probe.call_count == 1 and db.writes == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'unsure',
    [
        LanguageDecision('en', 0.6, 'audio_lid', 30.0),  # noisy English: not Parakeet-safe, but not evidence
        LanguageDecision('zh', 0.7, 'audio_lid', 30.0),  # unsupported language below the LID floor
        LanguageDecision('zh', 0.85, 'audio_lid', 5.0),  # short probe below the stricter short-audio floor
    ],
)
async def test_an_unsure_multilingual_answer_is_never_recorded_and_every_unit_probes_again(monkeypatch, unsure):
    assert not unsure.parakeet_safe
    db = FakeFirestore()
    _, probe, _ = await per_unit_upload(monkeypatch, db, [unsure, unsure], unit_count=2)
    assert probe.call_count == 2 and db.writes == []


@pytest.mark.asyncio
async def test_mixed_conversation_records_at_the_first_multilingual_unit(monkeypatch):
    db = FakeFirestore()
    _, probe, contexts = await per_unit_upload(monkeypatch, db, [EN, ZH], unit_count=2)
    assert probe.call_count == 2 and db.writes == [('put', DOC_ID)]
    assert db.docs[COLLECTION, DOC_ID]['language'] == 'zh'
    # The English unit kept its own Parakeet-safe decision; nothing inherited it.
    assert [proof['stt_language'] for proof in proofs(contexts)] == ['en', 'zh']


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'row',
    [
        stored(expires_in=-timedelta(seconds=1)),
        stored(evidence='unavailable'),
        stored('und'),
        {'language': 'ja'},
        # The floors would now call this Parakeet-safe: it is re-probed, never inherited.
        stored('en', confidence=0.99),
    ],
)
async def test_an_expired_malformed_or_now_safe_record_probes_and_is_replaced(monkeypatch, row):
    db = FakeFirestore()
    db.docs[COLLECTION, DOC_ID] = row
    misses = reuse_count('miss')
    _, probe, contexts = await per_unit_upload(monkeypatch, db, [JA])
    assert probe.call_count == 1 and db.reads == 1 and reuse_count('miss') == misses + 1
    assert db.writes == [('put', DOC_ID)] and db.docs[COLLECTION, DOC_ID]['language'] == 'ja'
    assert proofs(contexts)[0]['stt_language'] == 'ja'


@pytest.mark.asyncio
async def test_a_read_error_probes_every_unit_writes_nothing_and_the_upload_continues(monkeypatch, caplog):
    db = FakeFirestore()
    db.read_error = RuntimeError('synthetic-owner synthetic-conversation unavailable')
    errors = reuse_count('read_error')
    with caplog.at_level('WARNING'):
        _, probe, _ = await per_unit_upload(monkeypatch, db, [JA, JA], unit_count=2)
    assert probe.call_count == 2 and db.reads == 1 and db.writes == []
    assert reuse_count('read_error') == errors + 1
    lines = [r.getMessage() for r in caplog.records if 'batch_language_decision_reuse' in r.getMessage()]
    assert lines == ['event=batch_language_decision_reuse outcome=read_error exception_type=RuntimeError']


@pytest.mark.asyncio
async def test_a_write_error_never_fails_the_upload(monkeypatch, caplog):
    db = FakeFirestore()
    db.write_error = RuntimeError('synthetic-owner write failed')
    errors = reuse_count('write_error')
    with caplog.at_level('WARNING'):
        _, probe, contexts = await per_unit_upload(monkeypatch, db, [JA, JA], unit_count=2)
    # One write attempt per upload; the unrecorded decision is not reused, so the next unit probes.
    assert probe.call_count == 2 and len(db.writes) == 1 and reuse_count('write_error') == errors + 1
    assert [proof['stt_language'] for proof in proofs(contexts)] == ['ja', 'ja']
    lines = [r.getMessage() for r in caplog.records if 'batch_language_decision_reuse' in r.getMessage()]
    assert lines == ['event=batch_language_decision_reuse outcome=write_error exception_type=RuntimeError']


@pytest.mark.asyncio
@pytest.mark.parametrize('raw', ['false', 'False', ' FALSE '])
async def test_kill_switch_off_reads_and_writes_nothing_and_every_unit_probes(monkeypatch, raw):
    monkeypatch.setenv('BATCH_LANGUAGE_DECISION_REUSE_ENABLED', raw)
    db = FakeFirestore()
    db.docs[COLLECTION, DOC_ID] = stored()
    _, probe, _ = await per_unit_upload(monkeypatch, db, [JA, JA], unit_count=2)
    assert probe.call_count == 2 and db.reads == 0 and db.writes == [] and db.collections == []


@pytest.mark.asyncio
async def test_an_upload_without_a_conversation_is_unchanged(monkeypatch):
    db = FakeFirestore()
    _, probe, _ = await per_unit_upload(monkeypatch, db, [JA, JA], unit_count=2, conversation=None)
    assert probe.call_count == 2 and db.collections == []


@pytest.mark.asyncio
async def test_a_declared_input_language_never_reads(monkeypatch):
    db = FakeFirestore()
    db.docs[COLLECTION, DOC_ID] = stored()
    response, staged, probe = await upload(
        monkeypatch, user_language='multi', conversation_language='en', mode='dark', store=store_for(db)
    )
    assert response.status_code == 503 and len(staged) == 1 and probe.call_count == 1 and db.collections == []


@pytest.mark.asyncio
async def test_sampled_upload_of_a_multilingual_conversation_keeps_legacy_without_a_probe(monkeypatch):
    speaking(monkeypatch)
    db = FakeFirestore()
    db.docs[COLLECTION, DOC_ID] = stored()
    response, staged, probe = await upload(
        monkeypatch, user_language='en', conversation_language='und', mode='on', store=store_for(db)
    )
    assert response is None and staged == [] and not probe.called and db.reads == 1 and db.writes == []


@pytest.mark.asyncio
async def test_sampled_speech_unit_multilingual_answer_is_recorded(monkeypatch):
    db = FakeFirestore()
    speaking(monkeypatch, SPEECH)
    response, _, probe = await upload(
        monkeypatch,
        user_language='en',
        conversation_language='und',
        mode='on',
        store=store_for(db),
        decision=JA,
    )
    assert response is None and probe.call_count == 1 and db.writes == [('put', DOC_ID)]


@pytest.mark.asyncio
async def test_sampled_silent_unit_multilingual_answer_is_not_recorded(monkeypatch):
    db = FakeFirestore()
    speaking(monkeypatch, None, SPEECH)
    answers = iter([JA, EN])
    response, staged, probe = await upload(
        monkeypatch,
        user_language='en',
        conversation_language='und',
        mode='on',
        unit_count=2,
        store=store_for(db),
        decision=lambda *a, **k: next(answers),
    )
    # The silent unit's answer is not the conversation's language; the speech sample admits.
    assert response.status_code == 503 and len(staged) == 1 and probe.call_count == 2 and db.writes == []


def test_store_reads_one_point_document_and_rejects_unavailable_answers():
    db = FakeFirestore()
    assert decisions_store.read(db, NAMESPACE, 'u', 'c') == decisions_store.ReadResult(None, False)
    assert db.collections == [COLLECTION] and db.reads == 1
    assert decisions_store.document_id('u', 'c') == decisions_store.document_id('u', 'c')
    assert decisions_store.document_id('u', 'c') != decisions_store.document_id('u', 'd')
    assert decisions_store.storable('und', 0.0, 'unavailable', None) is None
    assert decisions_store.storable('ja', 0.9, 'declared', None) is None
    assert decisions_store.storable('ja', float('nan'), 'audio_lid', 6.0) is None
    # Only a vendor answer is ever recorded; a self-gate verdict never sticks.
    assert decisions_store.storable('ja', 0.9, 'self_lid', None) is None
    assert decisions_store.storable('ja', 0.9, 'audio_lid', None) == decisions_store.StoredDecision(
        'ja', 0.9, 'audio_lid', None
    )


def test_ttl_policy_covers_both_stages_with_the_seven_day_window():
    policy = Path(__file__).resolve().parents[2] / 'deploy' / 'batch-pipeline' / 'language-decision-retention.json'
    assert json.loads(policy.read_text())['decision_retention_days'] == decisions_store.TTL.days == 7
    assert ttl_resources('demo-synthetic', policy_path=policy) == [
        f'projects/demo-synthetic/databases/(default)/collectionGroups/batch_pipeline_{stage}_language_decisions'
        '/fields/expires_at'
        for stage in ('prod', 'dev')
    ]


# --- custody: the memo write is fenced like every batch intake write (lead2 on #26818) ---


@pytest.mark.asyncio
async def test_the_write_fence_proves_the_authorized_generation_and_conversation_first(monkeypatch):
    db = FakeFirestore()
    await per_unit_upload(monkeypatch, db, [JA])
    # Intake authorized privacy generation 0 for this owner; the fence re-proves it and the conversation.
    assert db.privacy_checks == [('synthetic-owner', ('synthetic-conversation',), 0)]
    assert db.tx_reads == 1 and db.writes == [('put', DOC_ID)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    'reason',
    [
        'privacy_generation_changed',  # an account purge advanced the owner's generation
        'account_deleted',
        'conversation_deleted',  # a conversation purge wrote its tombstone first
    ],
)
@pytest.mark.parametrize('prior', [None, 'expired'])
async def test_a_purge_that_finishes_before_the_memo_write_is_never_undone(monkeypatch, caplog, reason, prior):
    db = FakeFirestore()
    if prior:
        db.docs[COLLECTION, DOC_ID] = stored(expires_in=-timedelta(seconds=1))

    def purge_finishes():
        # The purge scanned and erased this owner's/conversation's rows while the probe ran.
        db.docs.pop((COLLECTION, DOC_ID), None)
        db.refusal = reason

    db.before_fence = purge_finishes
    fenced, recorded = reuse_count('fenced'), reuse_count('recorded')
    with caplog.at_level('INFO'):
        _, probe, contexts = await per_unit_upload(monkeypatch, db, [JA, JA], unit_count=2)
    # Nothing recreated, nothing read or written past the refusal; the upload still stages every unit
    # with its own probe answer, exactly as without reuse.
    assert (COLLECTION, DOC_ID) not in db.docs and db.writes == [] and db.tx_reads == 0
    assert probe.call_count == 2 and [proof['stt_language'] for proof in proofs(contexts)] == ['ja', 'ja']
    assert reuse_count('fenced') == fenced + 1 and reuse_count('recorded') == recorded
    lines = [r.getMessage() for r in caplog.records if 'batch_language_decision_reuse' in r.getMessage()]
    assert lines == ['event=batch_language_decision_reuse outcome=fenced']


@pytest.mark.asyncio
async def test_a_concurrent_refresh_of_an_expired_row_is_adopted_not_overwritten(monkeypatch):
    db = FakeFirestore()
    db.docs[COLLECTION, DOC_ID] = stored(expires_in=-timedelta(seconds=1))
    # Another upload read the same expired row and committed its fresh decision first.
    db.before_fence = lambda: db.docs.__setitem__((COLLECTION, DOC_ID), stored('zh'))
    recorded, adopted = reuse_count('recorded'), reuse_count('adopted')
    _, probe, contexts = await per_unit_upload(monkeypatch, db, [JA], unit_count=2)
    assert db.writes == [] and db.docs[COLLECTION, DOC_ID]['language'] == 'zh'
    # Every write transaction is counted once: this one kept the concurrent decision.
    assert reuse_count('recorded') == recorded and reuse_count('adopted') == adopted + 1
    # This unit keeps its own answer; the next unit reuses the live decision without a probe.
    assert probe.call_count == 1 and [proof['stt_language'] for proof in proofs(contexts)] == ['ja', 'zh']


def test_two_refreshes_of_one_expired_row_keep_the_first_fresh_decision():
    db = FakeFirestore()
    store = ReuseStore(db)
    db.docs[COLLECTION, DOC_ID] = stored(expires_in=-timedelta(seconds=1))
    first = decisions_store.StoredDecision('ja', 0.97, 'audio_lid', 30.0)
    second = decisions_store.StoredDecision('zh', 0.95, 'audio_lid', 30.0)

    def record(decision):
        return store.run(
            lambda view: decisions_store.record(
                view,
                'synthetic-owner',
                'synthetic-conversation',
                decision,
                conversation_ids=('synthetic-conversation',),
                expected_generation=0,
            )
        )

    assert record(first) == (True, first)
    assert record(second) == (False, first)
    assert db.writes == [('put', DOC_ID)] and db.docs[COLLECTION, DOC_ID]['language'] == 'ja'
