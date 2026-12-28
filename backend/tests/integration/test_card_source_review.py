"""Owner list publication across source decisions on loopback Firestore."""

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from google.api_core.exceptions import FailedPrecondition, InvalidArgument, ServiceUnavailable
from google.cloud import firestore
from google.cloud.firestore_v1.document import DocumentReference

from database import _client, card_list_review, conversation_merge_jobs, legal_holds, merged_sources
from database import conversation_batch_purge_jobs as jobs
from database import conversation_tombstones, conversations, review_change_sources, review_changes
from database import review_store
from database.review_memory_changes import MemoryEdit
from models.product_memory import LedgerWriteReason, MemorySubjectScope
from models.review import ChangeRef, ReviewChange
from routers import review
from tests.integration.test_integration_deleted_pieces_emulator import _at, _claim
from tests.integration.test_owed_sources_emulator import _run
from tests.integration.test_list_projection_firestore import page as page, seed
from tests.integration.test_review_surface_emulator import _canonical_control
from tests.support.pre_coalescing_worker import load_worker
from tests.support.purge_dispatch import purge_tasks as purge_tasks
from utils.memory.knowledge_ledger import LedgerProvenance, save_fact
from utils.memory.memory_service import MemoryService
from utils.other.list_budget import ListReadBudget
from utils.conversations import deletion_batch_purge

FIELD = card_list_review.FIELD


def _owe(user, ids):
    client = _client.get_firestore_client()

    @firestore.transactional
    def record(tx):
        refs = jobs.owe_source(tx, client, user.id, 'parent', ids)
        tx.set(user.collection(jobs.TOMBSTONES).document('parent'), {'conversation_id': 'parent'})
        return refs

    return record(client.transaction())


def _dispatch(ref):
    ref.update({'source_due': jobs._now()})
    generation, _ = jobs.claim_dispatch(ref.id)
    old = load_worker().jobs
    assert old.begin_run(ref.id, generation, firestore_client=_client.get_firestore_client())[0] == 'superseded'
    return generation


def _review(user, cid):
    return (
        _client.get_firestore_client()
        .collection(jobs.COLLECTION)
        .document(jobs.REVIEW_PREFIX + jobs.job_id(user.id, cid))
    )


def _donor(user):
    seed(user, 0, 2, 10)
    rows = user.collection('conversations')
    rows.document('other').update({'deleted': True, 'sync_merged_into': 'parent'})
    return rows.document('card'), user.collection(jobs.TOMBSTONES).document('other')


def test_source_read_includes_pieces_and_transfer(page):
    user, _ = page
    card, marker = _donor(user)
    rows = user.collection('conversations')
    rows.document('other').update(
        {
            'v3_recording_ids': firestore.DELETE_FIELD,
            'recording_pieces': [{'recording_id': 'source'}],
            'v3_claims_transferred_to': 'target',
        }
    )
    rows.document('target').set({'id': 'target'})
    assert merged_sources.claim(user.id, 'parent', ['other']) == ['other']
    for ref in (card, rows.document('target'), rows.document('source')):
        assert ref.get().get(FIELD) and ref.get().update_time == marker.get().update_time


def test_source_commit_interrupted_before_publication(page, monkeypatch):
    user, _ = page
    card, marker = _donor(user)
    debt = _owe(user, 'other')
    generation = _dispatch(debt)
    erase = MagicMock()
    with monkeypatch.context() as patch:
        patch.setattr(card_list_review, 'mark', MagicMock(side_effect=RuntimeError('interrupted')))
        with pytest.raises(RuntimeError, match='interrupted'):
            jobs.run_source(debt.id, generation, erase=erase)
    assert not marker.get().exists and not card.get().to_dict().get(FIELD)
    assert debt.get().exists and not erase.called
    assert jobs.run_source(debt.id, generation, erase=erase) == 'erased'
    assert marker.get().exists and card.get().get(FIELD) and marker.get().update_time == card.get().update_time


def test_multiple_owed_sources_publish_independently(page):
    user, _ = page
    rows = user.collection('conversations')
    for key in ('one', 'two'):
        rows.document(key).set({'deleted': True, 'v3_recording_ids': [key + '-recording']})
        rows.document(key + '-card').set({'v3_recording_ids': [key + '-recording']})
    first, second = _owe(user, ['one', 'two', 'one'])
    for ref, key in [(second, 'two'), (first, 'one')]:
        assert jobs.run_source(ref.id, _dispatch(ref), erase=MagicMock()) == 'erased'
        card = rows.document(key + '-card').get()
        assert card.get(FIELD) and card.update_time == user.collection(jobs.TOMBSTONES).document(key).get().update_time
    assert not first.get().exists and not second.get().exists


def test_source_settles_with_review_still_due(page, monkeypatch):
    user, _ = page
    card, marker = _donor(user)
    debt = _owe(user, 'other')
    review = _review(user, 'other')
    with monkeypatch.context() as patch:
        patch.setattr(card_list_review, 'mark', MagicMock(side_effect=FailedPrecondition('changed')))
        assert jobs.run_source(debt.id, _dispatch(debt), erase=MagicMock()) == 'erased'
    assert marker.get().exists and not debt.get().exists and not card.get().to_dict().get(FIELD)
    # Even if an earlier purge consumer has retired the ordinary job, publication is still owed.
    jobs.job_ref(_client.get_firestore_client(), user.id, 'other').delete()
    assert review.get().get('review_sources') == ['source']
    assert not {'uid', 'due_at', 'generation'} & review.get().to_dict().keys()
    assert jobs.run_review(review.id, _dispatch(review)) == 'published'
    assert not review.get().exists and card.get().get(FIELD)


@pytest.mark.parametrize('held', [True, False])
def test_combined_obligations_settle_separately(page, held):
    user, _ = page
    card, marker = _donor(user)
    extra = user.collection('conversations').document('extra')
    extra.set({'id': 'extra'})
    debt = _owe(user, 'other')
    debt.update({'review_cards': ['extra'], 'review_sources': ['spare']})
    owed_at = debt.get().get('source_owed_at')
    if held:
        legal_holds.place_legal_hold(user.id, issuer='legal_hold_service')
    try:
        erased = MagicMock()
        assert jobs.run_source(debt.id, _dispatch(debt), erase=erased) == ('held' if held else 'erased')
        review = _review(user, 'other')
        assert review.get().get('review_sources') == ['spare']
        before = debt.get().to_dict()
        assert jobs.run_review(review.id, _dispatch(review)) == 'published'
        assert extra.get().get(FIELD) and not review.get().exists
        assert debt.get().to_dict() == before
        if held:
            assert before['source_owed_at'] == owed_at and before['source_due'] > jobs._now()
            assert not marker.get().exists and not erased.called and not card.get().to_dict().get(FIELD)
        else:
            assert before is None and erased.called and marker.get().exists and card.get().get(FIELD)
    finally:
        if held:
            legal_holds.place_legal_hold(user.id, issuer='legal_hold_service', active=False)


def test_source_decision_during_neighbour_merge(page):
    user, _ = page
    card, marker = _donor(user)
    client = _client.get_firestore_client()
    job = client.collection(conversation_merge_jobs.COLLECTION).document()
    card.update({'status': 'merging', 'merge_job_id': job.id})
    job.set(
        dict(
            uid=user.id,
            kind=conversation_merge_jobs.KIND,
            status='leased',
            merge_target_id='next',
            conversation_ids=['card'],
            phase='recovering',
            lease_epoch=1,
        )
    )
    try:
        assert merged_sources.claim(user.id, 'parent', ['other']) == ['other']
        assert card.get().get(FIELD) and card.get().update_time == marker.get().update_time
        assert conversation_merge_jobs.finish_recovery(job.id, 1, firestore_client=client)
        assert card.get().get(FIELD) and card.get().get('status') == 'completed'
    finally:
        job.delete()


def test_change_list_omits_a_copied_heading(page, monkeypatch):
    user, _ = page
    card, _ = _donor(user)
    monkeypatch.setattr(review_change_sources.store, 'client', _client.get_firestore_client)
    change = {'change': {'refs': [{'type': 'conversation', 'id': card.id, 'label': 'Heading'}]}}
    assert review_change_sources.without_marked(user.id, [change]) == [change]
    assert merged_sources.claim(user.id, 'parent', ['other']) == ['other']
    assert not review_change_sources.without_marked(user.id, [change])


def test_new_marks_survive_an_earlier_publication(page, monkeypatch):
    user, _ = page
    client = _client.get_firestore_client()
    review = _review(user, 'other')
    rows = user.collection('conversations')
    for key in ('first', 'later'):
        rows.document(key).set({'id': key})

    def add(key):
        writer = client.batch()
        jobs.keep_review(writer, client, user.id, 'other', {'review_cards': firestore.ArrayUnion([key])})
        writer.commit()

    add('first')
    generation = _dispatch(review)
    resume = card_list_review.resume

    def interleave(*args):
        add('later')
        return resume(*args)

    with monkeypatch.context() as patch:
        patch.setattr(card_list_review, 'resume', interleave)
        with pytest.raises(FailedPrecondition):
            jobs.run_review(review.id, generation)
    assert set(review.get().get('review_cards')) == {'first', 'later'}
    next_generation = _dispatch(review)
    assert jobs.run_review(review.id, generation) == 'superseded'
    assert jobs.run_review(review.id, next_generation) == 'published'
    assert not review.get().exists and all(rows.document(key).get().get(FIELD) for key in ('first', 'later'))


def test_review_task_retries_an_outstanding_card(page, purge_tasks, monkeypatch):
    user, _ = page
    card, _ = _donor(user)
    with monkeypatch.context() as patch:
        patch.setattr(card_list_review, 'LIMIT', 0)
        assert merged_sources.claim(user.id, 'parent', ['other']) == ['other']
    jobs.job_ref(_client.get_firestore_client(), user.id, 'other').delete()
    ref = _review(user, 'other')
    assert ref.get().get('source_due') <= jobs._now()

    def dispatch():
        purge_tasks.clear()
        deletion_batch_purge.reconcile_conversation_batch_purges()
        (task,) = [task for task in purge_tasks if task['job_id'] == ref.id]
        assert _run(task).status_code == 200

    update = DocumentReference.update

    def full(self, fields, **kwargs):
        if self == card and FIELD in fields:
            raise InvalidArgument('maximum entity size is 1048576 bytes')
        return update(self, fields, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(DocumentReference, 'update', full)
        dispatch()
    assert ref.get().get('review_cards') == [card.id] and not card.get().to_dict().get(FIELD)
    assert jobs._now() < ref.get().get('source_due') <= jobs._now() + timedelta(seconds=jobs.REDRIVE_SECONDS)
    ref.update({'source_due': jobs._now()})
    dispatch()
    assert card.get().get(FIELD) and not ref.get().exists


def test_new_revision_after_split_supersedes_source_task(page, monkeypatch):
    user, _ = page
    _, marker = _donor(user)
    debt = _owe(user, 'other')
    debt.update({'review_cards': ['card']})
    generation = _dispatch(debt)
    get = DocumentReference.get

    def interleave(self, **kwargs):
        snap = get(self, **kwargs)
        if self == debt and 'review_cards' not in snap.to_dict():
            debt.update({'review_cards': ['later']})
            return get(self, **kwargs)
        return snap

    erase = MagicMock()
    with monkeypatch.context() as patch:
        patch.setattr(DocumentReference, 'get', interleave)
        assert jobs.run_source(debt.id, generation, erase=erase) == 'superseded'
    assert not marker.get().exists and not erase.called
    assert debt.get().get('review_cards') == ['later']
    assert _review(user, 'other').get().get('review_cards') == ['card']


def test_merge_without_a_new_cut_leaves_sibling_unmarked(page):
    user, _ = page
    seed(user, 0, 2, 10)
    conversation_tombstones.record_deletion(user.id, 'other', kept_by_merge=True)
    assert not user.collection('conversations').document('card').get().to_dict().get(FIELD)


@pytest.mark.parametrize('overlap', [True, False])
def test_history_and_undo_check_the_current_card(page, monkeypatch, overlap):
    user, http = page
    seed(user, 0, 2, 10)
    rows = user.collection('conversations')
    card = rows.document('card')
    card.update({'user_title': 'Before'})
    if not overlap:
        card.update({'started_at': _at(10), 'finished_at': _at(20)})
        rows.document('source').update({'claims': [_claim('other', 0, 10), _claim('card', 10, 20)]})
    conversation_tombstones.record_deletion(user.id, 'other')
    assert card.get().get(FIELD)
    monkeypatch.setenv('REVIEW_SURFACE_MODE', 'on')
    monkeypatch.setattr(review_changes, 'sync_conversations', MagicMock())
    http.app.include_router(review.router)
    change = ReviewChange(
        change_id='edit', kind='title_conversation', title='Title', created_at=datetime.now(timezone.utc)
    )
    edit = review_changes.AgentEdit(collection='conversations', document_id=card.id, patch={'user_title': 'After'})
    review_changes.record_agent_change(user.id, change, [edit], edit_key='edit')
    assert [item.change_id for item in review_changes.list_changes(user.id).changes] == ([] if overlap else ['edit'])
    assert http.post('/v1/review/changes/edit/undo').status_code == (409 if overlap else 200)
    assert card.get().get('user_title') == ('After' if overlap else 'Before')


def test_history_isolates_card_reads_and_shares_one_allowance(page, monkeypatch):
    user, _ = page
    ids = ['bad', 'good', 'later', 'plain']
    for cid in ids:
        user.collection('conversations').document(cid).set({'id': cid, FIELD: cid != 'plain'})
    changes = [{'change': {'refs': [{'type': 'conversation', 'id': cid}]}} for cid in ids]
    load = conversations.get_conversations_by_id_without_photos

    def unavailable(uid, keys, **kwargs):
        if keys == ['bad']:
            raise ServiceUnavailable('busy')
        return load(uid, keys, **kwargs)

    monkeypatch.setattr(conversations, 'get_conversations_by_id_without_photos', unavailable)
    assert review_change_sources.without_marked(user.id, changes) == changes[1:]
    monkeypatch.setenv('OMI_LIST_READ_MAX_DOCUMENTS', '2')
    shown = review_change_sources.without_marked(user.id, changes)
    assert len(shown) == 2 and shown[-1] == changes[3] and shown[0] in changes[1:3]


@pytest.fixture(params=['title', 'memory', 'merge'])
def journal_edit(page, monkeypatch, request):
    user, http = page
    seed(user, 0, 2, 10)
    rows = user.collection('conversations')
    rows.document('card').update({'user_title': 'Before', 'started_at': _at(10), 'finished_at': _at(20)})
    rows.document('source').update({'claims': [_claim('other', 0, 10), _claim('card', 10, 20)]})
    conversation_tombstones.record_deletion(user.id, 'other')
    assert rows.document('card').get().get(FIELD)
    monkeypatch.setenv('REVIEW_SURFACE_MODE', 'on')
    monkeypatch.setattr(review_changes, 'sync_conversations', MagicMock())
    http.app.include_router(review.router)
    change = ReviewChange(
        change_id='edit',
        kind='title_conversation' if request.param == 'title' else 'merge_memories',
        title='Synthetic edit',
        refs=[ChangeRef(type='conversation', id='card', label='Source')],
        created_at=datetime.now(timezone.utc),
    )
    if request.param == 'title':
        edit = review_changes.AgentEdit(collection='conversations', document_id='card', patch={'user_title': 'After'})
        review_changes.record_agent_change(user.id, change, [edit], edit_key='edit')
    else:
        _canonical_control(user, user.id)
        monkeypatch.setattr(MemoryService, '_invalidate_prompt_cache', lambda *args: None)
        ids = [
            save_fact(
                user.id,
                content,
                provenance=LedgerProvenance(source_id='seed', source_type='agent_conclusion', action_id=content),
                write_reason=LedgerWriteReason.agent_reusable_conclusion,
                subject_scope=MemorySubjectScope.third_party,
                subject_entity_id='org',
                db_client=_client.get_firestore_client(),
            )
            for content in ['First fact', 'Second fact']
        ]
        memory = MemoryEdit(
            memory_id=ids[0], content='Edited fact', duplicate_memory_id=ids[1] if request.param == 'merge' else None
        )
        review_changes.record_agent_change(user.id, change, memory_edit=memory, edit_key='edit')
    return user, http, request.param


def _journal_state(user):
    entry = user.collection('review_changes').document(review_store.safe_id('edit')).get()
    return entry.update_time, {doc.id for doc in user.collection('memory_commits').stream()}


@pytest.mark.parametrize('cause', ['outage', 'deadline', 'documents'])
def test_undo_retries_card_check(journal_edit, monkeypatch, cause):
    user, http, _ = journal_edit
    user.collection('conversations').document('plain').set({'id': 'plain', 'user_title': 'Plain'})
    plain = ReviewChange(
        change_id='plain', kind='title_conversation', title='Plain', created_at=datetime.now(timezone.utc)
    )
    edit = review_changes.AgentEdit(collection='conversations', document_id='plain', patch={'user_title': 'New'})
    review_changes.record_agent_change(user.id, plain, [edit], edit_key='plain')
    assert {change.change_id for change in review_changes.list_changes(user.id).changes} == {'plain', 'edit'}
    before = _journal_state(user)
    with monkeypatch.context() as patch:
        if cause == 'outage':
            patch.setattr(conversations, 'budgeted_get_all', MagicMock(side_effect=ServiceUnavailable('busy')))
        else:
            limit = {'seconds': 0} if cause == 'deadline' else {'max_documents': 1}
            budget = ListReadBudget.for_request(None, route='review', strict_documents=True, **limit)
            patch.setattr(review, 'list_read_budget_for_request', lambda *a, **kw: budget)
        response = http.post('/v1/review/changes/edit/undo')
        assert response.status_code == 503
        assert response.json()['detail'] == 'Review temporarily unavailable'
        assert _journal_state(user) == before
        if cause == 'deadline':
            patch.setenv('OMI_LIST_READ_BUDGET_SECONDS', '0')
        elif cause == 'documents':
            patch.setenv('OMI_LIST_READ_MAX_DOCUMENTS', '1')
        assert [change.change_id for change in review_changes.list_changes(user.id).changes] == ['plain']
    assert http.post('/v1/review/changes/edit/undo').json()['undone']
    applied = _journal_state(user)
    assert applied != before
    with monkeypatch.context() as patch:
        patch.setattr(conversations, 'budgeted_get_all', MagicMock(side_effect=ServiceUnavailable('busy')))
        retry = http.post('/v1/review/changes/edit/undo')
        assert retry.status_code == 200
        assert retry.json()['undone'] and not retry.json()['title'] and not retry.json()['refs']
    assert http.post('/v1/review/changes/edit/undo').json()['undone']
    assert _journal_state(user) == applied


def test_discarded_card_is_checked_for_undo(journal_edit):
    user, http, kind = journal_edit
    user.collection('conversations').document('card').update({'discarded': True})
    assert [change.change_id for change in review_changes.list_changes(user.id).changes] == ['edit']
    # A discarded card can still be a reference, but cannot itself be edited.
    assert http.post('/v1/review/changes/edit/undo').status_code == (409 if kind == 'title' else 200)


def test_undo_rejects_marked_target(journal_edit):
    user, http, _ = journal_edit
    conversation_tombstones.record_deletion(user.id, 'card')
    before = _journal_state(user)
    assert http.post('/v1/review/changes/edit/undo').status_code == 409
    assert _journal_state(user) == before


@pytest.mark.parametrize('journal_edit', ['memory', 'merge'], indirect=True)
@pytest.mark.parametrize('cause', ['outage', 'deadline', 'documents'])
def test_memory_undo_acknowledges_commit_with_one_allowance(journal_edit, monkeypatch, cause):
    user, http, _ = journal_edit
    reads = []
    get_all = conversations.budgeted_get_all

    def read(client, refs, budget):
        reads.append(budget)
        if len(reads) > 1:
            if cause == 'outage':
                raise ServiceUnavailable('busy')
            reads[0].mark_exhausted(cause)
        return get_all(client, refs, budget)

    monkeypatch.setattr(conversations, 'budgeted_get_all', read)
    response = http.post('/v1/review/changes/edit/undo')
    assert response.status_code == 200
    assert len(reads) == 2 and reads[0] is reads[1]
    assert response.json()['undone'] and not response.json()['title'] and not response.json()['refs']
    applied = _journal_state(user)
    monkeypatch.setattr(conversations, 'budgeted_get_all', get_all)
    retry = http.post('/v1/review/changes/edit/undo')
    assert retry.json()['undone'] and retry.json()['title'] == 'Synthetic edit'
    assert _journal_state(user) == applied
