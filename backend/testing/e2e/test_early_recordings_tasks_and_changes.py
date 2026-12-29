"""The same two recordings in task lists, the change journal, the protection-level migration and other counts.

Each test also asserts what belongs to ``later``, so an empty answer cannot pass.
"""

from datetime import datetime, timedelta, timezone

import pytest

from early_recording_fixture import MARK, PAIRED, UID, WORD, account, row

pytestmark = pytest.mark.usefixtures('account')

ONE_MARK = [{'pre_pairing_quarantined': True}, {'home_hidden_reason': 'pre_account_untrusted_capture'}]


@pytest.fixture(params=ONE_MARK, ids=['flag', 'reason'])
def marked_task(request, live_user):
    """The task of ``early`` carries the mark itself, one of its two forms at a time."""
    task = live_user.collection('action_items').document('early')
    task.update(request.param)
    return task


@pytest.fixture()
def app_key(monkeypatch):
    import routers.integration as routes

    monkeypatch.setattr(routes, 'verify_api_key', lambda *_args: True)
    monkeypatch.setattr(routes.apps_utils, 'get_available_app_by_id', lambda *_args, **_options: {'id': 'app'})
    monkeypatch.setattr(routes.redis_db, 'get_enabled_apps', lambda _uid: ['app'])
    monkeypatch.setattr(routes.apps_utils, 'app_can_read_tasks', lambda _app: True)
    return {'Authorization': 'Bearer key'}


def test_a_list_of_one_recordings_tasks(account, client, app_key):
    def lists(cid):
        yield account(f'/v1/action-items?conversation_id={cid}').text
        yield account(f'/v1/dev/user/action-items?conversation_id={cid}', 'dev').text
        yield account(f'/v1/tools/action-items?conversation_id={cid}').text
        yield client.get(f'/v2/integrations/app/tasks?uid={UID}&conversation_id={cid}', headers=app_key).text

    for early, absent, later in zip(lists('early'), lists('absent'), lists('later')):
        assert early.replace('early', 'ID') == absent.replace('absent', 'ID')
        assert WORD not in early and 'harbor' in later


@pytest.mark.parametrize('sync', [{'sync_requested': True}, {'exported': True, 'export_platform': 'apple_reminders'}])
def test_a_task_with_the_mark_is_in_no_list(account, client, live_user, app_key, marked_task, sync):
    for name in ('early', 'later'):
        live_user.collection('action_items').document(name).update(sync)
    paths = [
        ('app', '/v1/action-items'),
        ('app', '/v1/action-items/ids'),
        ('app', '/v1/action-items/ids?completed=false'),
        ('app', '/v1/action-items/pending-sync?platform=apple_reminders'),
        ('app', '/v1/tools/action-items'),
        ('dev', '/v1/dev/user/action-items'),
    ]
    answers = [account(path, who) for who, path in paths]
    answers.append(client.get(f'/v2/integrations/app/tasks?uid={UID}', headers=app_key))
    for answer in answers:
        assert answer.status_code == 200, answer.text
        assert WORD not in answer.text and '"early"' not in answer.text, answer.request.url
        assert 'harbor' in answer.text or '"later"' in answer.text, answer.request.url


@pytest.mark.parametrize('limit', [1, 2, 10])
def test_the_sync_feed_leaves_it_out_and_still_moves_on(live_user, marked_task, limit):
    from database.action_item_sync import get_action_items_sync_page

    tasks = live_user.collection('action_items')
    for number, name in enumerate(('later', 'last')):
        moved = PAIRED + timedelta(hours=number * 2)
        tasks.document(name).set({**tasks.document('later').get().to_dict(), 'updated_at': moved})
        tasks.document(f'hidden-{number}').set({**ONE_MARK[0], 'updated_at': moved + timedelta(hours=1)})
    # test_early_recording_undo_emulator.py asks for the next pages: this database has no resume position.
    rows, resume = get_action_items_sync_page(UID, limit=limit)
    assert [row['id'] for row in rows] == ['later', 'last'][:limit]
    assert (resume and resume[1]) == ('later' if limit == 1 else None)


def test_it_cannot_be_reordered(client, auth_headers, marked_task):
    before = marked_task.get().to_dict()

    def move(*names, **change):
        items = [{'id': name, **change} for name in names]
        answer = client.patch('/v1/action-items/batch', headers=auth_headers, json={'items': items})
        assert answer.status_code == 200, answer.text
        return answer.json()

    moved = move('early', 'later', 'absent', sort_order=3)
    assert (moved['missing_ids'], moved['updated_ids']) == (['early', 'absent'], ['later'])
    assert move('absent', 'early', indent_level=1)['missing_ids'] == ['absent', 'early']
    # An entry that changes nothing says the same of every id.
    nothing = move('early', 'absent')
    assert (nothing['missing_ids'], nothing['noop_ids']) == ([], ['early', 'absent'])
    assert marked_task.get().to_dict() == before


@pytest.mark.parametrize('locked', [False, True])
def test_it_is_not_deleted_with_others(client, auth_headers, live_user, marked_task, monkeypatch, locked):
    import routers.action_items as routes

    vectors, told = [], []
    monkeypatch.setattr(routes, 'delete_action_item_vectors_batch', lambda _uid, ids: vectors.append(ids))
    monkeypatch.setattr(
        routes,
        'send_action_items_batch_deletion_message',
        lambda user_id, action_item_ids: told.append(action_item_ids),
    )
    marked_task.update({'is_locked': locked})
    before = marked_task.get().to_dict()

    def delete(*ids):
        return client.post('/v1/action-items/batch-delete', headers=auth_headers, json={'ids': ids})

    early, absent = delete('early'), delete('absent')
    assert early.status_code == absent.status_code == 200
    assert early.text.replace('early', 'ID') == absent.text.replace('absent', 'ID')
    both = delete('early', 'later')
    assert (both.status_code, both.json()['deleted_ids']) == (200, ['early', 'later'])
    assert marked_task.get().to_dict() == before
    assert not live_user.collection('action_items').document('later').get().exists
    assert (vectors, told) == ([[], ['absent'], ['later']], [['early'], ['absent'], ['early', 'later']])


def test_a_locked_task_still_stops_the_deletion_of_others(client, auth_headers, live_user):
    live_user.collection('action_items').document('later').update({'is_locked': True})
    ids = {'ids': ['absent', 'later']}
    assert client.post('/v1/action-items/batch-delete', headers=auth_headers, json=ids).status_code == 402
    assert live_user.collection('action_items').document('later').get().exists


def test_a_retry_key_does_not_find_it(client, auth_headers, live_user, marked_task):
    for name in ('early', 'later'):
        live_user.collection('action_items').document(name).update({'idempotency_key': f'key-{name}'})

    def create(key):
        body = {'description': 'new'}
        made = client.post('/v1/action-items', headers={**auth_headers, 'Idempotency-Key': key}, json=body)
        assert made.status_code == 200, made.text
        return made.json()

    made = create('key-early')
    assert made['id'] != 'early' and made['description'] == 'new'
    assert create('key-early')['id'] == made['id']
    assert create('key-later')['id'] == 'later'


def test_it_is_not_counted(account, live_user):
    count = '/v1/conversations/later/action-items/count'
    tasks = live_user.collection('action_items')
    tasks.document('done').set({'conversation_id': 'later', 'completed': True})
    shown = {'total': 2, 'completed': 1, 'incomplete': 1}
    assert account(count).json() == shown
    for number, mark in enumerate([*ONE_MARK, {'hidden': True}, {'suppressed': True}, {'deleted': True}]):
        tasks.document(f'hidden-{number}').set({'conversation_id': 'later', 'completed': True, **mark})
    assert account(count).json() == shown


def test_ticking_its_task_changes_no_row_in_it(live_user):
    from database.conversations import set_task_completion_on_action_items

    for cid, word, changed in (('early', WORD, False), ('later', 'harbor', True)):
        assert set_task_completion_on_action_items(UID, cid, 'task', f'{word} task', True) == changed
        (row_in_it,) = live_user.collection('conversations').document(cid).get().to_dict()['structured']['action_items']
        assert row_in_it['completed'] == changed


def test_other_readers_of_a_task_with_the_mark(live_user, fake_firestore, marked_task):
    from database import action_items, proactivity, task_recommendations, workstreams
    from utils.summary_context.composer_default_context import live

    assert action_items.get_active_action_item_by_description(UID, f'{WORD} task') is None
    assert action_items.get_active_action_item_by_description(UID, 'harbor task')['id'] == 'later'
    for kind in ('action_item', 'conversation'):
        assert not proactivity.source_visible(fake_firestore, UID, {'source_kind': kind, 'source_id': 'early'})
        assert proactivity.source_visible(fake_firestore, UID, {'source_kind': kind, 'source_id': 'later'})
    tasks = task_recommendations.load_canonical_product_state(UID, firestore_client=fake_firestore)['tasks']
    assert 'harbor' in str(tasks) and WORD not in str(tasks)
    stored = [live_user.collection('action_items').document(name).get() for name in ('early', 'later')]
    shown, _, incomplete = workstreams._task_responses_from_snapshots(
        stored, context='test', uid=UID, client=fake_firestore, events=[]
    )
    assert [task.id for task in shown] == ['later'] and not incomplete
    assert [live(snapshot.to_dict()) for snapshot in stored] == [False, True]


@pytest.mark.parametrize('mark', ONE_MARK, ids=['flag', 'reason'])
def test_the_protection_level_migration(account, client, auth_headers, live_user, mark):
    recordings = live_user.collection('conversations')
    clear = {'pre_pairing_quarantined': False, 'home_hidden_reason': None}
    recordings.document('early').update({**clear, **mark})
    recordings.document('early').collection('photos').document('p').set({'id': 'p', 'description': WORD})
    before = recordings.document('early').get().to_dict()

    asked = account('/v1/users/migration/requests?target_level=enhanced')
    assert asked.status_code == 200, asked.text
    ids = {item['id'] for item in asked.json()['needs_migration'] if item['type'] == 'conversation'}
    assert ids == {'later'}

    one = {'type': 'conversation', 'id': 'early', 'target_level': 'enhanced'}
    batch = {'requests': [one, {**one, 'id': 'later'}]}
    for path, body in (('requests', one), ('batch-requests', batch)):
        answer = client.post(f'/v1/users/migration/{path}', headers=auth_headers, json=body)
        assert answer.status_code == 200, answer.text
    assert recordings.document('early').get().to_dict() == before
    assert recordings.document('early').collection('photos').document('p').get().to_dict()['description'] == WORD
    assert recordings.document('later').get().to_dict()['data_protection_level'] == 'enhanced'


@pytest.mark.parametrize('mark', ONE_MARK, ids=['flag', 'reason'])
def test_the_protection_level_of_a_memory_with_the_mark(account, client, auth_headers, live_user, mark):
    memories = live_user.collection('memories')
    for name, fields in (('early', mark), ('later', {})):
        memories.document(name).set({'id': name, 'content': 'x', 'data_protection_level': 'standard', **fields})
    before = memories.document('early').get().to_dict()

    asked = account('/v1/users/migration/requests?target_level=enhanced').json()['needs_migration']
    assert {item['id'] for item in asked if item['type'] == 'memory'} == {'later'}
    one = {'type': 'memory', 'id': 'early', 'target_level': 'enhanced'}
    for path, body in (('requests', one), ('batch-requests', {'requests': [one, {**one, 'id': 'later'}]})):
        answer = client.post(f'/v1/users/migration/{path}', headers=auth_headers, json=body)
        assert answer.status_code == 200, answer.text
    assert memories.document('early').get().to_dict() == before
    assert memories.document('later').get().to_dict()['data_protection_level'] == 'enhanced'


def test_a_correction_in_it_is_neither_listed_nor_undone(client, auth_headers, live_user, monkeypatch):
    from database import review_changes, review_store

    monkeypatch.setenv('REVIEW_SURFACE_MODE', 'on')
    row('other', PAIRED + timedelta(days=2))
    for cid in ('other', 'later'):
        line = {'segment_id': 's1', 'text': f'{cid} corrected'}
        changed = client.patch(f'/v1/conversations/{cid}/segments/text', headers=auth_headers, json=line)
        assert changed.status_code == 200, changed.text
    stored = [review_store.decode_doc(UID, doc.to_dict()) for doc in live_user.collection('review_changes').stream()]
    change = {row['transcript_overlay']['conversation_id']: row['change']['change_id'] for row in stored}

    def listed():
        return {row.change_id for row in review_changes.list_changes(UID).changes}

    assert listed() == set(change.values())

    live_user.collection('conversations').document('other').update(MARK)
    before = live_user.collection('conversations').document('other').get().to_dict()
    assert listed() == {change['later']}
    refused = client.post(f"/v1/review/changes/{change['other']}/undo", headers=auth_headers)
    assert (refused.status_code, refused.json()) == (409, {'detail': 'Edit target no longer available'})
    assert live_user.collection('conversations').document('other').get().to_dict() == before
    assert client.post(f"/v1/review/changes/{change['later']}/undo", headers=auth_headers).status_code == 200


def test_a_settled_change_is_not_answered_with_its_text(client, auth_headers, live_user, monkeypatch):
    from database import review_store

    monkeypatch.setenv('REVIEW_SURFACE_MODE', 'on')
    monkeypatch.setattr('utils.other.endpoints._enforce_rate_limit', lambda *_args, **_options: None)
    now = datetime.now(timezone.utc)
    withheld = [*ONE_MARK, *({'promotion': mark} for mark in ONE_MARK), {'promotion': {'hidden': True}}]
    for number, mark in enumerate(withheld):
        live_user.collection('memory_items').document(f'marked-{number}').set({'status': 'active', **mark})
    live_user.collection('memory_items').document('fine').set({'status': 'active', 'promotion': {'category': 'x'}})
    live_user.collection('action_items').document('own-mark').set({'conversation_id': 'later', **ONE_MARK[1]})

    def memory(cid, name='absent'):
        return {'memory_id': name, 'content': WORD, 'evidence': [{'conversation_id': cid}]}

    def kinds(cid, memory_id):
        rewrite = {'phase': 'applied', 'memory_edit': {'content': WORD}, 'active_memory_id': memory_id}
        merge = {**rewrite, 'memory_merge': True, 'active_memory_ids': [memory_id], 'active_memory_id': None}
        yield {'transcript_overlay': {'conversation_id': cid}}
        yield {'edits': [{'collection': 'conversations', 'document_id': cid}]}
        yield {'edits': [{'collection': 'action_items', 'document_id': cid}]}
        yield {**rewrite, 'before': memory(cid)}
        yield {**merge, 'before': [memory('later'), memory(cid)]}
        yield {'memory_hygiene': {'edit': {}, 'before': {'absent': memory(cid)}, 'after': {}}}
        yield {**rewrite, 'before': memory('later')}
        yield {**rewrite, 'active_memory_id': None, 'before': memory('later', memory_id)}
        yield {**merge, 'before': [memory('later'), memory('later')]}
        yield {'memory_hygiene': {'edit': {}, 'before': {memory_id: memory('later')}, 'after': {}}}
        yield {'memory_hygiene': {'edit': {}, 'before': {}, 'after': {memory_id: memory('later')}}}

    def settled(fields, undone):
        change = {'change_id': 'settled', 'kind': 'other', 'title': WORD, 'summary': WORD, 'undone': undone}
        change |= {'created_at': now, 'refs': []}
        stored = {'change': change, 'created_at': now, 'edit_key': 'settled', 'edits': [], 'revision': 0, **fields}
        live_user.collection('review_changes').document(review_store.safe_id('settled')).set(
            review_store.encode_doc(UID, stored)
        )
        # Asking for what is already so changes nothing, and answers with the change.
        return client.post(f"/v1/review/changes/settled/{'undo' if undone else 'redo'}", headers=auth_headers)

    refused = [fields for number in range(len(withheld)) for fields in kinds('early', f'marked-{number}')]
    refused += [{'edits': [{'collection': 'action_items', 'document_id': 'own-mark'}]}]
    for undone in (False, True):
        for fields in refused:
            answer = settled(fields, undone)
            assert (answer.status_code, WORD in answer.text) == (409, False), (fields, answer.text)
        for fields in kinds('later', 'fine'):
            answer = settled(fields, undone)
            assert (answer.status_code, WORD in answer.text) == (200, True), (fields, answer.text)


def test_a_change_to_what_was_made_from_it_is_not_listed(live_user):
    from database import review_changes, review_store

    def journal(name, *refs, **shown):
        now = datetime.now(timezone.utc)
        change = {'change_id': name, 'kind': 'other', 'title': name, 'created_at': now}
        change['refs'] = [{'type': kind, 'id': name, 'label': kind} for kind, name in refs]
        stored = {'change': change, 'created_at': now, 'edit_key': name, 'edits': [], **shown}
        live_user.collection('review_changes').document(name).set(review_store.encode_doc(UID, stored))

    def memory(*sources):
        return {'content': 'x', 'evidence': [{'conversation_id': cid} for cid in sources]}

    live_user.collection('action_items').document('own-mark').set({'conversation_id': 'later', **ONE_MARK[1]})
    for name, promotion in (('withheld', ONE_MARK[0]), ('fine', {})):
        live_user.collection('memory_items').document(name).set({'promotion': promotion})
        journal(f'active-{name}', active_memory_id=name)
    for cid in ('early', 'later'):
        journal(f'recording-{cid}', ('conversation', cid))
        journal(f'task-{cid}', ('task', cid))
        journal(f'memory-{cid}', before=memory(cid))
    journal('task-own-mark', ('task', 'own-mark'))
    journal('memory-both', before=memory('early', 'later'))
    shown = {change.change_id for change in review_changes.list_changes(UID).changes}
    assert shown == {'recording-later', 'task-later', 'memory-later', 'memory-both', 'active-fine'}


@pytest.mark.parametrize('mark', [*ONE_MARK, MARK], ids=['flag', 'reason', 'both'])
def test_the_number_of_recordings_in_a_day(live_user, mark):
    from database.daily_summaries import _count_quarantined_day_recordings

    recordings = live_user.collection('conversations')
    recordings.document('early').update({**{name: None for name in MARK}, **mark})
    around = (PAIRED - timedelta(days=9), PAIRED + timedelta(days=9))
    assert _count_quarantined_day_recordings(recordings, *around) == 1
    recordings.document('early').update({name: None for name in MARK})
    assert _count_quarantined_day_recordings(recordings, *around) == 0


@pytest.mark.parametrize('cached', ['', UID])
def test_a_public_link_finds_no_owner(live_user, cached):
    from database.conversations import discover_public_conversation_owner

    for cid, owner in (('early', ''), ('later', UID)):
        live_user.collection('conversations').document(cid).update({'visibility': 'shared'})
        assert discover_public_conversation_owner(cid, cached) == owner
