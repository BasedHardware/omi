"""Social tree: owner links are final, proposals wait for a yes, and every no is remembered."""

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from database import person_relations, review_changes, review_store as store, task_intelligence_control
from database.ports.people import PersonEntity
from models.agent_tools import HarnessQuestion, tool_schemas
from models.review import EntitySummary, RelationItem, ReviewItem, SamePersonItem
from routers import review as router
from tests.support.dream_firestore import DreamFirestore
from utils import dream_review_policy, entity_pages, relations, review
from utils.agent_capabilities import staging
from utils.task_intelligence import chat_first_eligibility

UID = 'synthetic-social-tree-owner'
QUOTE = 'Asha is my sister, she visits on Sundays'
RUN = 'synthetic-run'


@pytest.fixture
def harness(monkeypatch):
    db = DreamFirestore()
    monkeypatch.setattr(store, 'client', lambda: db)
    monkeypatch.setattr(store.firestore, 'transactional', lambda fn: fn)
    monkeypatch.setenv('REVIEW_SURFACE_MODE', 'on')
    monkeypatch.setenv('SOCIAL_TREE_REVIEW_MODE', 'on')
    monkeypatch.setattr(review, 'dream_visible', lambda uid: True)
    monkeypatch.setattr(review.speakers, 'get_prompts', lambda uid: SimpleNamespace(prompts=[]))
    monkeypatch.setattr(
        task_intelligence_control,
        'get_task_workflow_control',
        lambda uid: SimpleNamespace(workflow_mode='off', account_generation=0),
    )
    monkeypatch.setattr(
        chat_first_eligibility,
        'resolve_task_intelligence_for_user',
        lambda **kwargs: SimpleNamespace(intelligence_product_enabled=False),
    )
    # Only the filtered queries and the name lookup are substituted (their
    # shapes are driven by the query registry); transactions, encryption,
    # offers, the Dream lease and HTTP handlers are real.
    monkeypatch.setattr(
        store,
        'list_proposals',
        lambda uid: [
            store.require_doc(uid, row)
            for path, row in db.rows.items()
            if path[:-1] == ('users', uid, 'review_proposals') and row.get('status') == 'pending'
        ],
    )

    def links_touching(uid, entity_ids, **kwargs):
        ids = set(entity_ids)
        collected = {}
        for state in person_relations.VISIBLE_LINK_STATES:
            for side in ('a', 'b'):
                matching = [
                    {**store.decode_doc(uid, row), 'link_id': path[-1]}
                    for path, row in db.rows.items()
                    if path[:-1] == ('users', uid, 'person_relations')
                    and row.get('state') == state
                    and row.get(side) in ids
                ]
                matching.sort(key=lambda row: (row['updated_at'], row['link_id']), reverse=True)
                for row in matching[: person_relations.MAX_LINKS_PER_SIDE]:
                    collected[row['link_id']] = row
        return sorted(collected.values(), key=lambda row: (row['updated_at'], row['link_id']), reverse=True)

    monkeypatch.setattr(person_relations, 'links_touching', links_touching)
    monkeypatch.setattr(
        entity_pages.knowledge_graph,
        'get_knowledge_node',
        lambda uid, key: store.user(uid).collection('knowledge_nodes').document(key).get().to_dict(),
    )
    monkeypatch.setattr(
        entity_pages.users,
        'get_person',
        lambda uid, key: store.user(uid).collection('people').document(key).get().to_dict(),
    )

    def get_person_by_name(uid, name):
        for path, row in db.rows.items():
            if path[:-1] == ('users', uid, 'people') and row.get('is_dismissed') is not True and row.get('name') == name:
                return {**row, 'id': path[-1]}
        return None

    def count_people(uid):
        return len(
            [
                path
                for path, row in db.rows.items()
                if path[:-1] == ('users', uid, 'people') and row.get('is_dismissed') is not True
            ]
        )

    def delete_person(uid, person_id):
        db.rows.pop(('users', uid, 'people', person_id), None)

    def get_or_create_person_by_name(uid, data):
        existing = get_person_by_name(uid, data['name'])
        if existing is not None:
            return PersonEntity(**existing)
        store.user(uid).collection('people').document(data['id']).set({**data, 'is_user_created': True})
        return PersonEntity(**data)

    monkeypatch.setattr(relations.users_db, 'get_person_by_name', get_person_by_name)
    monkeypatch.setattr(relations.users_db, 'count_people', count_people)
    monkeypatch.setattr(relations.users_db, 'delete_person', delete_person)
    monkeypatch.setattr(relations.people_db, 'get_or_create_person_by_name', get_or_create_person_by_name)
    for key, name in (('a', 'Asha'), ('b', 'Bilal')):
        store.user(UID).collection('people').document(key).set({'id': key, 'name': name})
    db.collection('dream_users').document(UID).set({'lease': {'run_id': RUN}})
    app = FastAPI()
    app.include_router(router.router)
    app.dependency_overrides[router.auth.get_current_user_uid] = lambda: UID
    with TestClient(app) as client:
        yield client, db


def link_rows(db):
    return {path[-1]: row for path, row in db.rows.items() if path[:-1] == ('users', UID, 'person_relations')}


def rejection_rows(db):
    return [
        store.decode_doc(UID, row)
        for path, row in db.rows.items()
        if path[:-1] == ('users', UID, 'person_relation_rejections')
    ]


def listed(client, entity_id):
    response = client.get(f'/v1/entities/{entity_id}/relations')
    assert response.status_code == 200, response.text
    return response.json()['relations']


def add(client, **body):
    return client.post('/v1/relations', json={'a': 'person:a', 'b': 'user', 'kind': 'sibling', **body})


def summary(entity_id, name):
    return EntitySummary(entity_id=entity_id, type='person', name=name)


def question(relation='sister', kind='sibling', a=('person:a', 'Asha'), b=('user', 'You'), quote=QUOTE):
    item = HarnessQuestion(
        kind='relation',
        title='How are they related?',
        source_ref='conversations/toy#s1',
        quote=quote,
        relation=RelationItem(a=summary(*a), b=summary(*b), relation=relation, kind=kind, guess='Said so'),
        value=4,
        why_it_matters='Know who Asha is',
    )
    records = {'conversations/toy': {'transcript_segments': [{'id': 's1', 'text': quote}]}}
    return item, records


def ask(run_id=RUN, **kwargs):
    return dream_review_policy.ask_ranked(UID, *question(**kwargs), run_id)


def suggest(**kwargs):
    item, _ = question(**kwargs)
    ask(**kwargs)
    return store.dream_question_item_id(UID, item.kind, item.source_ref, item.quote)


def answer(client, item_id, decision):
    return client.post(f'/v3/review/items/{item_id}/answer', json={'relation': {'decision': decision}})


def offered_ids(client, version='v3'):
    response = client.get(f'/{version}/review/items')
    assert response.status_code == 200, response.text
    return [item['item_id'] for item in response.json()['items']]


def pair_link(db, a='person:a', b='user'):
    return store.decode_doc(UID, link_rows(db).get(person_relations.link_id(a, b)))


def people_count(db):
    return len([path for path in db.rows if path[:-1] == ('users', UID, 'people')])


def test_owner_link_is_listed_both_ways_and_removal_rejects_it(harness):
    client, db = harness
    response = add(client, relation='  Sister ')
    assert response.status_code == 200, response.text
    body = response.json()
    assert body['link_id'] == person_relations.link_id('person:a', 'user')
    assert (body['relation'], body['kind'], body['state'], body['decided_by_user']) == (
        'Sister',
        'sibling',
        'confirmed',
        True,
    )
    assert body['b'] == {'entity_id': 'user', 'name': 'You', 'is_placeholder': False}
    assert [row['link_id'] for row in listed(client, 'person:a')] == [body['link_id']]
    assert [row['link_id'] for row in listed(client, 'user')] == [body['link_id']]
    assert listed(client, 'person:b') == []

    assert client.delete(f"/v1/relations/{body['link_id']}").status_code == 204
    assert listed(client, 'person:a') == []
    assert pair_link(db)['state'] == 'rejected' and pair_link(db)['decided_by_user'] is True
    assert [(row['kind'], row['relation']) for row in rejection_rows(db)] == [('sibling', 'sister')]
    assert client.delete('/v1/relations/unknown').status_code == 404


def test_a_second_label_for_the_same_pair_replaces_the_first(harness):
    client, db = harness
    first = add(client, relation='sister').json()
    second = add(client, relation='elder sister').json()
    assert second['link_id'] == first['link_id']
    assert len(link_rows(db)) == 1
    assert [(row['relation'], row['kind']) for row in listed(client, 'person:a')] == [('elder sister', 'sibling')]
    # The reverse reading is its own ordered pair.
    reverse = add(client, a='user', b='person:a', relation='brother')
    assert reverse.json()['link_id'] != first['link_id']
    assert len(listed(client, 'person:a')) == 2


@pytest.mark.parametrize(
    'body',
    [
        {'a': 'user', 'relation': 'self'},
        {'relation': '   '},
        {'relation': 'x' * 81},
        {'relation': 'cousin', 'kind': 'cousin'},
        {'relation': 'sister', 'kind': None},
        {'relation': 'sister', 'a_name': 'Asha'},
        {'relation': 'sister', 'b': None},
    ],
)
def test_invalid_links_are_rejected(harness, body):
    client, db = harness
    assert add(client, **body).status_code == 422
    assert link_rows(db) == {}


def test_two_ids_for_one_merged_person_are_not_a_relation(harness):
    client, db = harness
    store.user(UID).collection('knowledge_nodes').document('person:b').set({'redirect_entity_id': 'person:a'})
    response = add(client, b='person:b', relation='cousin', kind='other')
    assert response.status_code == 409, response.text
    assert link_rows(db) == {}


def test_unknown_name_becomes_a_placeholder_person_and_a_known_name_links(harness):
    client, db = harness
    response = client.post(
        '/v1/relations', json={'a_name': 'Grandma', 'b': 'user', 'relation': 'grandmother', 'kind': 'grandparent'}
    )
    assert response.status_code == 200, response.text
    placeholder = response.json()['a']
    assert placeholder['name'] == 'Grandma' and placeholder['is_placeholder'] is True
    person = db.rows[('users', UID, 'people', placeholder['entity_id'].removeprefix('person:'))]
    assert person['is_placeholder'] is True and person['name'] == 'Grandma'

    linked = client.post('/v1/relations', json={'a_name': 'Asha', 'b': 'user', 'relation': 'sister', 'kind': 'sibling'})
    assert linked.json()['a'] == {'entity_id': 'person:a', 'name': 'Asha', 'is_placeholder': False}
    assert len([path for path in db.rows if path[:-1] == ('users', UID, 'people')]) == 3


def test_entity_page_shows_links_in_both_directions_with_kind_and_state(harness, monkeypatch):
    client, _ = harness
    monkeypatch.setattr(entity_pages, '_facts', lambda *args: ([], [], set()))
    monkeypatch.setattr(entity_pages.knowledge_graph, 'get_knowledge_edges', lambda uid: [])
    monkeypatch.setattr(entity_pages, '_entity_page_conversation_page', lambda uid: {})
    sister = add(client, relation='sister').json()
    manager = add(client, a='person:b', b='person:a', relation='manager', kind='colleague').json()
    store.user(UID).collection('people').document('a').set({'id': 'a', 'name': 'Asha Rao'})
    suggest(relation='friend', kind='friend', a=('person:b', 'Bilal'), b=('user', 'You'), quote='Bilal is my friend')

    page = entity_pages.get_entity_page(UID, 'person:a')
    by_id = {relation.link_id: relation for relation in page.relations}
    assert set(by_id) == {sister['link_id'], manager['link_id']}
    assert (by_id[sister['link_id']].a.name, by_id[sister['link_id']].b.name) == ('Asha Rao', 'You')
    assert (by_id[manager['link_id']].a.name, by_id[manager['link_id']].b.name) == ('Bilal', 'Asha Rao')
    assert by_id[manager['link_id']].kind == 'colleague'
    bilal = {relation.relation: relation.state for relation in entity_pages.get_entity_page(UID, 'person:b').relations}
    assert bilal == {'manager': 'confirmed', 'friend': 'proposed'}


def test_yes_confirms_with_an_undoable_change(harness):
    client, db = harness
    item_id = suggest()
    assert (pair_link(db)['state'], pair_link(db)['decided_by_user']) == ('proposed', False)
    assert offered_ids(client) == [item_id]

    response = answer(client, item_id, 'yes')
    assert response.status_code == 200, response.text
    assert response.json()['applied'] is True
    link = pair_link(db)
    assert (link['state'], link['decided_by_user'], link['sources']) == ('confirmed', True, ['toy'])
    assert offered_ids(client) == []

    change_id = 'review:' + store.safe_id(item_id)
    undone = client.post(f'/v1/review/changes/{change_id}/undo')
    assert undone.status_code == 200, undone.text
    assert undone.json()['undone'] is True
    assert (pair_link(db)['state'], pair_link(db)['decided_by_user']) == ('proposed', False)
    assert review_changes.agent_change_allowed(
        UID, relations.suggestion_key('person:a', 'user', 'sibling', 'sister')
    ) is False

    redone = client.post(f'/v1/review/changes/{change_id}/redo')
    assert redone.status_code == 200, redone.text
    assert [(row['relation'], row['state']) for row in listed(client, 'person:a')] == [('sister', 'confirmed')]


def test_not_sure_leaves_the_link_proposed(harness):
    client, db = harness
    item_id = suggest()
    assert offered_ids(client) == [item_id]
    response = answer(client, item_id, 'not_sure')
    assert response.status_code == 200, response.text
    assert (pair_link(db)['state'], pair_link(db)['decided_by_user']) == ('proposed', False)
    assert rejection_rows(db) == []


def test_a_rejection_blocks_the_same_proposal_for_good(harness):
    client, db = harness
    item_id = suggest()
    assert offered_ids(client) == [item_id]
    response = answer(client, item_id, 'no')
    assert response.status_code == 200, response.text
    assert response.json()['applied'] is False
    assert (pair_link(db)['state'], pair_link(db)['decided_by_user']) == ('rejected', True)
    assert [(row['a'], row['b'], row['kind'], row['relation']) for row in rejection_rows(db)] == [
        ('person:a', 'user', 'sibling', 'sister')
    ]

    # The owner later sets a different link; the rejection stays and still blocks the same words.
    add(client, relation='cousin', kind='other')
    gate = person_relations.rejection_ids(['person:a'], ['user'], 'sibling', ' SISTER ')
    assert person_relations.proposal_gate(UID, [], gate) == 'rejected'
    assert ask(relation='SISTER', quote='Asha, my sister, called') == 'suppressed'
    assert offered_ids(client) == []
    assert len(rejection_rows(db)) == 1
    assert pair_link(db)['relation'] == 'cousin'


def test_a_pending_card_is_withdrawn_once_its_words_are_rejected(harness):
    client, _ = harness
    item_id = suggest()
    assert offered_ids(client) == [item_id]
    add(client, relation='sister')
    client.delete('/v1/relations/' + person_relations.link_id('person:a', 'user'))
    assert offered_ids(client) == []


def test_a_proposal_never_overrides_a_decided_link(harness):
    client, db = harness
    add(client, relation='sister')
    suggest(relation='cousin', kind='other', quote='Asha is my cousin')
    assert offered_ids(client) == []
    link = pair_link(db)
    assert (link['relation'], link['kind'], link['state'], link['sources']) == ('sister', 'sibling', 'confirmed', [])

    assert ask(quote='My sister Asha is visiting') == 'suppressed'
    assert pair_link(db)['sources'] == []

    # A proposal queued just before the owner decided may only add its source.
    assert (
        person_relations.propose_link(
            UID,
            a='person:a',
            b='user',
            relation='Sister',
            kind='sibling',
            guess='Raced',
            source_id='toy',
            pair_ids=[],
            candidate_rejections=[],
        )
        == 'decided'
    )
    link = pair_link(db)
    assert (link['relation'], link['state'], link['sources']) == ('sister', 'confirmed', ['toy'])


def test_a_yes_after_the_owner_decided_differently_is_stale(harness):
    client, db = harness
    item_id = suggest()
    assert offered_ids(client) == [item_id]
    add(client, relation='cousin', kind='other')
    response = answer(client, item_id, 'yes')
    assert response.status_code == 409, response.text
    assert (pair_link(db)['relation'], pair_link(db)['state']) == ('cousin', 'confirmed')


def test_released_review_surfaces_never_offer_or_answer_relations(harness, monkeypatch):
    client, _ = harness
    monkeypatch.setattr(entity_pages, '_facts', lambda *args: ([], [], set()))
    monkeypatch.setattr(entity_pages.knowledge_graph, 'get_knowledge_edges', lambda uid: [])
    monkeypatch.setattr(entity_pages, '_entity_page_conversation_page', lambda uid: {})
    item_id = suggest()
    assert offered_ids(client, 'v1') == []
    assert offered_ids(client, 'v2') == []
    for version in ('v1', 'v2'):
        response = client.post(f'/{version}/review/items/{item_id}/answer', json={'not_sure': True})
        assert response.status_code == 409
    assert entity_pages.get_entity_page(UID, 'person:a').pending_question is None
    assert offered_ids(client) == [item_id]
    assert store.remaining_today(UID) == 3


def grandma(client):
    response = client.post(
        '/v1/relations', json={'a_name': 'Grandma', 'b': 'user', 'relation': 'grandmother', 'kind': 'grandparent'}
    )
    assert response.status_code == 200, response.text
    return response.json()['a']['entity_id']


def merge(monkeypatch, client, placeholder):
    """Answer a same-person card with the placeholder on the left, through the real merge."""

    def record_agent_change(uid, change, edits, *, edit_key, entity_merge, expected_documents, expected_records):
        # The ledger commit itself is out of scope; apply the projection it writes.
        for edit in edits:
            store.user(uid).collection(edit.collection).document(edit.document_id).set(edit.patch, merge=True)
        return change

    monkeypatch.setattr(review_changes, 'record_agent_change', record_agent_change)
    item = ReviewItem(
        item_id='same_person:grandma',
        kind='same_person',
        title='Same person?',
        created_at=datetime.now(timezone.utc),
        same_person=SamePersonItem(
            left=summary(placeholder, 'Grandma'), right=summary('person:a', 'Asha'), reason='Same family'
        ),
    )
    store.enqueue_review_proposal(UID, item, evidence_version='v1')
    assert offered_ids(client, 'v2') == [item.item_id]
    response = client.post(f'/v2/review/items/{item.item_id}/answer', json={'same_person': {'decision': 'yes'}})
    assert response.status_code == 200, response.text


def test_merging_a_placeholder_keeps_its_links_on_the_real_person(harness, monkeypatch):
    client, db = harness
    placeholder = grandma(client)
    merge(monkeypatch, client, placeholder)

    # The real person survives even though the card named the placeholder first.
    nodes = {path[-1]: row for path, row in db.rows.items() if path[:-1] == ('users', UID, 'knowledge_nodes')}
    assert nodes[placeholder]['redirect_entity_id'] == 'person:a'
    assert placeholder in nodes['person:a']['merged_entity_ids']
    links = listed(client, 'person:a')
    assert [(row['relation'], row['kind'], row['a']['entity_id'], row['a']['name']) for row in links] == [
        ('grandmother', 'grandparent', 'person:a', 'Asha')
    ]
    assert listed(client, placeholder) == links
    assert [row['a']['name'] for row in listed(client, 'user')] == ['Asha']


def test_merge_order_is_shared_by_review_and_dream_merges(harness):
    client, _ = harness
    placeholder = grandma(client)
    assert review_changes.merge_order(UID, placeholder, 'person:a') == ('person:a', placeholder)
    assert review_changes.merge_order(UID, 'person:a', placeholder) == ('person:a', placeholder)
    assert review_changes.merge_order(UID, 'person:b', 'person:a') == ('person:b', 'person:a')


def test_decisions_under_a_merged_id_still_bind_the_pair(harness, monkeypatch):
    client, db = harness
    placeholder = grandma(client)
    merge(monkeypatch, client, placeholder)

    # Decided under the placeholder id: Dream does not ask about (Asha, you) at all.
    assert ask(relation='grandma', kind='grandparent', quote='Asha is my grandma') == 'suppressed'
    # A rejection stored under the old id still matches the merged pair.
    pair = relations.resolve_pair(UID, 'person:a', 'user')
    assert [row['a'] for row in pair.rows] == [placeholder]
    old_rejection = person_relations.rejection_id(placeholder, 'user', 'grandparent', 'nanny')
    db.rows[('users', UID, 'person_relation_rejections', old_rejection)] = {
        'a': placeholder,
        'b': 'user',
        'kind': 'grandparent',
        'relation': 'nanny',
        'at': datetime.now(timezone.utc),
    }
    assert person_relations.proposal_gate(UID, [], pair.rejections('grandparent', 'Nanny')) == 'rejected'

    # The owner's new word for the pair replaces the old-id link instead of adding a second one.
    # 'nani' is Hindi for maternal grandmother: words are kept as written, in any language.
    assert add(client, relation='nani', kind='grandparent').status_code == 200
    assert list(link_rows(db)) == [person_relations.link_id('person:a', 'user')]
    assert [(row['relation'], row['link_id']) for row in listed(client, 'person:a')] == [
        ('nani', person_relations.link_id('person:a', 'user'))
    ]


def test_removing_a_merged_pair_does_not_bring_back_its_old_link(harness, monkeypatch):
    client, db = harness
    placeholder = grandma(client)
    merge(monkeypatch, client, placeholder)
    [shown] = listed(client, 'person:a')
    assert shown['link_id'] == person_relations.link_id(placeholder, 'user')

    assert client.delete(f"/v1/relations/{shown['link_id']}").status_code == 204
    assert listed(client, 'person:a') == []
    assert list(link_rows(db)) == [person_relations.link_id('person:a', 'user')]
    assert pair_link(db)['state'] == 'rejected'


def test_the_pair_winner_is_chosen_before_rejected_links_are_hidden(harness, monkeypatch):
    client, db = harness
    placeholder = grandma(client)
    merge(monkeypatch, client, placeholder)
    # A newer owner rejection under the current id, an older confirmed link under the merged id.
    newer = datetime.now(timezone.utc)
    db.rows[('users', UID, 'person_relations', person_relations.link_id('person:a', 'user'))] = store.encode_doc(
        UID,
        {
            'a': 'person:a',
            'b': 'user',
            'relation': 'grandmother',
            'kind': 'grandparent',
            'state': 'rejected',
            'decided_by_user': True,
            'guess': None,
            'sources': [],
            'updated_at': newer,
        },
    )
    assert listed(client, 'person:a') == []


def test_relation_cards_are_a_v3_contract_only():
    from pydantic import ValidationError

    from models.review import ReviewAnswerV2, ReviewAnswerV3, ReviewItemV2, ReviewItemV3

    card = ReviewItemV3(
        item_id='relation:toy',
        kind='relation',
        title='How are they related?',
        created_at=datetime.now(timezone.utc),
        relation=RelationItem(
            a=summary('person:a', 'Asha'), b=summary('user', 'You'), relation='sister', kind='sibling', guess='Said so'
        ),
    )
    with pytest.raises(ValidationError):
        ReviewItemV2.model_validate(card.model_dump())
    with pytest.raises(ValidationError):
        ReviewItemV3.model_validate({**card.model_dump(), 'relation': None})
    with pytest.raises(ValidationError):
        RelationItem.model_validate({**card.relation.model_dump(), 'kind': 'cousin'})
    assert ReviewAnswerV3(relation={'decision': 'no'}).relation.decision == 'no'
    with pytest.raises(ValidationError):
        ReviewAnswerV2.model_validate({'relation': {'decision': 'no'}})
    with pytest.raises(ValidationError):
        ReviewAnswerV3.model_validate({'relation': {'decision': 'no'}, 'same_person': {'decision': 'yes'}})


def proposals(db):
    return [row for path, row in db.rows.items() if path[:-1] == ('users', UID, 'review_proposals')]


def test_a_dry_run_or_lost_lease_writes_nothing(harness):
    _, db = harness
    with pytest.raises(store.ReviewConflict, match='dream_lease_lost'):
        ask(run_id='dry-run')
    assert link_rows(db) == {} and proposals(db) == []


def test_a_suppressed_or_capped_question_leaves_no_link(harness):
    _, db = harness
    key = relations.suggestion_key('person:a', 'user', 'sibling', 'sister')
    store.user(UID).collection('review_do_not_redo').document(store.safe_id(key)).set({'edit_key': key})
    assert ask() == 'suppressed'
    assert link_rows(db) == {} and proposals(db) == []

    today = datetime.now(timezone.utc).date().isoformat()
    db.collection('dream_users').document(UID).set({'lease': {'run_id': RUN}, 'question_day': today, 'questions': 3})
    assert ask(relation='elder sister', quote='Asha is my elder sister') == 'suggestion_cap'
    assert link_rows(db) == {} and proposals(db) == []


def test_relation_questions_are_off_by_default(harness, monkeypatch):
    client, db = harness
    monkeypatch.delenv('SOCIAL_TREE_REVIEW_MODE')
    assert ask() == 'disabled'
    assert link_rows(db) == {} and proposals(db) == [] and offered_ids(client) == []
    item, records = question()
    with pytest.raises(ValueError, match='agent_relation_questions_disabled'):
        asyncio.run(staging.stage(UID, item, records, authority='dream'))
    ask_schema = next(tool for tool in tool_schemas(authority='dream') if tool['function']['name'] == 'ask')
    harness_question = ask_schema['function']['parameters']['$defs']['HarnessQuestion']
    assert 'relation' not in harness_question['properties']['kind']['enum']
    assert 'relation' not in harness_question['properties']

    monkeypatch.setenv('SOCIAL_TREE_REVIEW_MODE', 'on')
    ask_schema = next(tool for tool in tool_schemas(authority='dream') if tool['function']['name'] == 'ask')
    assert 'relation' in ask_schema['function']['parameters']['$defs']['HarnessQuestion']['properties']['kind']['enum']
    assert ask() == 'suggested'
    assert pair_link(db)['state'] == 'proposed'


def test_entity_page_keeps_the_newest_links(harness, monkeypatch):
    client, _ = harness
    for index in range(entity_pages.MAX_RELATED + 2):
        response = client.post(
            '/v1/relations',
            json={'a': 'person:a', 'b_name': f'Friend {index}', 'relation': 'friend', 'kind': 'friend'},
        )
        assert response.status_code == 200, response.text
    links = listed(client, 'person:a')
    assert len(links) == entity_pages.MAX_RELATED
    newest = entity_pages.MAX_RELATED + 1
    assert [row['b']['name'] for row in links[:2]] == [f'Friend {newest}', f'Friend {newest - 1}']
    assert 'Friend 0' not in {row['b']['name'] for row in links}


def test_the_same_name_on_both_sides_creates_no_placeholder(harness):
    client, db = harness
    response = client.post(
        '/v1/relations', json={'a_name': 'Grandma', 'b_name': ' grandma ', 'relation': 'grandmother', 'kind': 'grandparent'}
    )
    assert response.status_code == 409, response.text
    unknown = client.post(
        '/v1/relations',
        json={'a_name': 'Grandma', 'b': 'person:missing', 'relation': 'grandmother', 'kind': 'grandparent'},
    )
    assert unknown.status_code == 404, unknown.text
    assert people_count(db) == 2 and link_rows(db) == {}


def test_a_pending_card_is_withdrawn_once_the_owner_decides_the_pair(harness):
    client, _ = harness
    item_id = suggest()
    assert offered_ids(client) == [item_id]
    add(client, relation='cousin', kind='other')
    assert offered_ids(client) == []


def test_guesses_and_the_journal_are_stored_encrypted(harness):
    client, db = harness
    item_id = suggest()
    raw = link_rows(db)[person_relations.link_id('person:a', 'user')]
    assert set(raw['guess']) == {'review_encrypted_v1'}
    assert set(raw['relation']) == {'review_encrypted_v1'}
    assert offered_ids(client) == [item_id]
    assert answer(client, item_id, 'yes').status_code == 200
    journal = db.rows[('users', UID, 'review_changes', store.safe_id('review:' + store.safe_id(item_id)))]
    assert set(journal['person_relation']) == {'review_encrypted_v1'}
    assert (pair_link(db)['guess'], pair_link(db)['relation']) == ('Said so', 'sister')

    # A rejection's words are encrypted too, and only ever read by exact id.
    assert add(client, a='person:b', relation='Best Friend', kind='friend').status_code == 200
    client.delete('/v1/relations/' + person_relations.link_id('person:b', 'user'))
    [raw_rejection] = [
        row for path, row in db.rows.items() if path[:-1] == ('users', UID, 'person_relation_rejections')
    ]
    assert set(raw_rejection['relation']) == {'review_encrypted_v1'}
    assert [row['relation'] for row in rejection_rows(db)] == ['best friend']
    gate = person_relations.rejection_ids(['person:b'], ['user'], 'friend', 'best friend')
    assert person_relations.proposal_gate(UID, [], gate) == 'rejected'

    # Rows written before encryption still read.
    legacy = {
        'a': 'user',
        'b': 'person:b',
        'relation': 'neighbour',
        'kind': 'friend',
        'state': 'confirmed',
        'decided_by_user': True,
        'guess': 'Old plain guess',
        'sources': [],
        'updated_at': datetime.now(timezone.utc),
    }
    store.user(UID).collection('person_relations').document(person_relations.link_id('user', 'person:b')).set(legacy)
    assert [(row['relation'], row['guess']) for row in listed(client, 'person:b')] == [('neighbour', 'Old plain guess')]
    assert [row['relation'] for row in relations.resolve_pair(UID, 'user', 'person:b').rows] == ['neighbour']


def test_a_retry_heals_a_card_queued_without_its_link(harness, monkeypatch):
    client, db = harness
    record = relations.record_proposal
    calls = []

    def flaky(uid, proposal):
        calls.append(proposal.key)
        if len(calls) == 1:
            raise store.ReviewConflict('transient')
        return record(uid, proposal)

    monkeypatch.setattr(relations, 'record_proposal', flaky)
    with pytest.raises(store.ReviewConflict):
        ask()
    assert len(proposals(db)) == 1 and link_rows(db) == {}
    assert ask() == 'already_suggested'
    assert pair_link(db)['state'] == 'proposed'
    assert len(calls) == 2 and len(proposals(db)) == 1


def test_an_owner_decision_during_the_ask_is_the_reported_outcome(harness, monkeypatch):
    client, db = harness
    record = relations.record_proposal

    def owner_decides_first(uid, proposal):
        person_relations.set_user_link(uid, a='person:a', b='user', relation='cousin', kind='other')
        return record(uid, proposal)

    monkeypatch.setattr(relations, 'record_proposal', owner_decides_first)
    assert ask() == 'decided'
    assert (pair_link(db)['relation'], pair_link(db)['state']) == ('cousin', 'confirmed')
    assert offered_ids(client) == []


def test_redo_after_an_undo_keeps_the_confirmed_link_sources(harness, monkeypatch):
    client, db = harness
    placeholder = grandma(client)
    item_id = suggest(
        relation='cousin', kind='other', a=(placeholder, 'Grandma'), b=('person:b', 'Bilal'), quote='Grandma is his cousin'
    )
    merge(monkeypatch, client, placeholder)
    assert offered_ids(client) == [item_id]
    assert answer(client, item_id, 'yes').status_code == 200
    canonical = person_relations.link_id('person:a', 'person:b')
    assert pair_link(db, 'person:a', 'person:b')['sources'] == ['toy']

    change_id = 'review:' + store.safe_id(item_id)
    assert client.post(f'/v1/review/changes/{change_id}/undo').status_code == 200
    assert canonical not in link_rows(db)
    assert client.post(f'/v1/review/changes/{change_id}/redo').status_code == 200
    link = pair_link(db, 'person:a', 'person:b')
    assert (link['state'], link['sources']) == ('confirmed', ['toy'])


def test_a_pair_is_read_exactly_by_id_however_many_links_its_people_have(harness, monkeypatch):
    client, db = harness
    old = datetime(2026, 1, 1, tzinfo=timezone.utc)
    owner_row = {
        'a': 'user',
        'b': 'person:a',
        'relation': 'brother',
        'kind': 'sibling',
        'state': 'confirmed',
        'decided_by_user': True,
        'guess': None,
        'sources': [],
        'updated_at': old,
    }
    links = store.user(UID).collection('person_relations')
    links.document(person_relations.link_id('user', 'person:a')).set(store.encode_doc(UID, owner_row))
    for index in range(person_relations.MAX_LINKS_PER_SIDE + 20):
        other = f'person:friend-{index}'
        newer = dict(owner_row, b=other, relation='friend', kind='friend', updated_at=datetime.now(timezone.utc))
        links.document(person_relations.link_id('user', other)).set(store.encode_doc(UID, newer))

    def no_listing(*args, **kwargs):
        raise AssertionError('pair decisions must not list links')

    monkeypatch.setattr(person_relations, 'links_touching', no_listing)
    pair = relations.resolve_pair(UID, 'user', 'person:a')
    assert [row['relation'] for row in pair.rows] == ['brother']
    assert ask(relation='cousin', kind='other', a=('user', 'You'), b=('person:a', 'Asha'), quote='I am her cousin') == (
        'suppressed'
    )
    assert relations.card_withdrawn(
        UID,
        RelationItem(
            a=summary('user', 'You'), b=summary('person:a', 'Asha'), relation='cousin', kind='other', guess='Guess'
        ),
    )
    added = add(client, a='user', b='person:a', relation='elder brother')
    assert added.status_code == 200, added.text
    pair_rows = [row for row in link_rows(db).values() if row['b'] == 'person:a']
    assert len(pair_rows) == 1 and store.decode_doc(UID, pair_rows[0])['relation'] == 'elder brother'


def test_truncating_merged_identities_logs_a_warning(harness, caplog):
    _, db = harness
    merged_ids = [f'person:old-{index}' for index in range(person_relations.MAX_IDENTITIES + 3)]
    store.user(UID).collection('knowledge_nodes').document('person:a').set({'merged_entity_ids': merged_ids})
    with caplog.at_level('WARNING', logger=person_relations.__name__):
        endpoint = entity_pages.relation_endpoint(UID, 'person:a')
    assert len(endpoint['identities']) == person_relations.MAX_IDENTITIES
    assert 'truncating' in caplog.text and 'MAX_IDENTITIES' in caplog.text


def test_many_removed_links_do_not_push_older_confirmed_links_off_the_page(harness):
    client, db = harness
    old = datetime(2026, 1, 1, tzinfo=timezone.utc)
    confirmed_id = person_relations.link_id('person:a', 'user')
    store.user(UID).collection('person_relations').document(confirmed_id).set(
        store.encode_doc(
            UID,
            {
                'a': 'person:a',
                'b': 'user',
                'relation': 'sister',
                'kind': 'sibling',
                'state': 'confirmed',
                'decided_by_user': True,
                'guess': None,
                'sources': [],
                'updated_at': old,
            },
        )
    )
    now = datetime.now(timezone.utc)
    for index in range(person_relations.MAX_LINKS_PER_SIDE + 20):
        other = f'person:removed-{index}'
        store.user(UID).collection('person_relations').document(person_relations.link_id('person:a', other)).set(
            store.encode_doc(
                UID,
                {
                    'a': 'person:a',
                    'b': other,
                    'relation': 'friend',
                    'kind': 'friend',
                    'state': 'rejected',
                    'decided_by_user': True,
                    'guess': None,
                    'sources': [],
                    'updated_at': now,
                },
            )
        )
    assert [(row['link_id'], row['relation']) for row in listed(client, 'person:a')] == [(confirmed_id, 'sister')]


def test_placeholder_creation_cleans_up_orphan_on_failure_and_enforces_cap(harness, monkeypatch):
    client, db = harness
    # Creating two placeholders together succeeds.
    both = client.post(
        '/v1/relations',
        json={'a_name': 'Uncle', 'b_name': 'Aunt', 'relation': 'husband', 'kind': 'partner'},
    )
    assert both.status_code == 200, both.text
    assert both.json()['a']['is_placeholder'] is True and both.json()['b']['is_placeholder'] is True
    assert people_count(db) == 4

    # If creating b fails after a is created, the new a placeholder is cleaned up (no orphan).
    real_create = relations.people_db.get_or_create_person_by_name

    def fail_on_b(uid, data):
        if data['name'] == 'BrokenB':
            raise RuntimeError('simulated write failure')
        return real_create(uid, data)

    monkeypatch.setattr(relations.people_db, 'get_or_create_person_by_name', fail_on_b)
    with pytest.raises(RuntimeError, match='simulated write failure'):
        client.post(
            '/v1/relations',
            json={'a_name': 'TempA', 'b_name': 'BrokenB', 'relation': 'friend', 'kind': 'friend'},
        )
    assert people_count(db) == 4
    monkeypatch.setattr(relations.people_db, 'get_or_create_person_by_name', real_create)

    # Enforces MAX_PLACEHOLDERS and leaves no orphan if b hits the cap after a is created.
    monkeypatch.setattr(relations, 'MAX_PLACEHOLDERS', 5)
    capped = client.post(
        '/v1/relations',
        json={'a_name': 'FirstNew', 'b_name': 'SecondOverCap', 'relation': 'friend', 'kind': 'friend'},
    )
    assert capped.status_code == 409, capped.text
    assert people_count(db) == 4

    # Linking an existing person by name still works even at the cap.
    monkeypatch.setattr(relations, 'MAX_PLACEHOLDERS', 4)
    existing = client.post(
        '/v1/relations',
        json={'a_name': 'Asha', 'b_name': 'Bilal', 'relation': 'colleague', 'kind': 'colleague'},
    )
    assert existing.status_code == 200, existing.text
    assert people_count(db) == 4


def test_another_user_cannot_list_or_delete_a_link(harness):
    client, db = harness
    created = add(client, relation='sister')
    assert created.status_code == 200, created.text
    link_id = created.json()['link_id']

    other_uid = 'synthetic-social-tree-other'
    store.user(other_uid).collection('people').document('a').set({'id': 'a', 'name': 'Other Asha'})
    client.app.dependency_overrides[router.auth.get_current_user_uid] = lambda: other_uid
    try:
        assert listed(client, 'person:a') == []
        assert listed(client, 'user') == []
        assert client.delete(f'/v1/relations/{link_id}').status_code == 404
    finally:
        client.app.dependency_overrides[router.auth.get_current_user_uid] = lambda: UID

    assert [(row['link_id'], row['relation']) for row in listed(client, 'person:a')] == [(link_id, 'sister')]
    assert pair_link(db)['state'] == 'confirmed'
