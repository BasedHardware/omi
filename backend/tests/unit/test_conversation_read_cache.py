"""Margin 50 W2D: the display-only conversation read cache (``database.conversation_read_cache``).

Proves: repeated display reads of one conversation reach Firestore once; a hit is a private deep copy (no shared
mutable state); this process's own writes fence the entry before and after the RPC, and a read that raced a write
never stores; TTL and size are bounded; reads that guard writes never use it; and the kill switch, a zero TTL or a
missing write probe restore a Firestore read every time.
"""

import pytest
from google.cloud.firestore_v1.types import Document, Write

from database import conversation_read_cache as cache

REAL_EPOCH = cache._epoch  # pyright: ignore[reportPrivateUsage]
from database import conversations as conversations_db
from database import firestore_write_probe as probe

DOC = 'projects/p/databases/(default)/documents/users/u/conversations/c'


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    cache.clear()
    monkeypatch.delenv(cache.ENV, raising=False)
    monkeypatch.delenv(cache.TTL_ENV, raising=False)
    monkeypatch.setattr(probe, '_installed', True)
    monkeypatch.setattr(cache, '_epoch', lambda uid, cid: EPOCH[(uid, cid)] if (uid, cid) in EPOCH else 'n:0')
    EPOCH.clear()
    yield
    cache.clear()


# The cross-instance Redis epoch each test sees (database.conversation_epoch); 'n:0' unless set; None is unreadable.
EPOCH: dict = {}


@pytest.fixture
def firestore(monkeypatch):
    """Count document reads behind get_conversation; each read returns the current stored row."""

    class Store:
        reads = 0
        row: dict | None = {'id': 'c', 'title': 'first', 'transcript_segments': [{'text': 'hello'}]}

    def read(uid, conversation_id, **_):
        Store.reads += 1
        row = Store.row
        return None if row is None else {**row, 'transcript_segments': list(row['transcript_segments'])}

    monkeypatch.setattr(conversations_db, '_get_conversation_with_photos', read)
    monkeypatch.setattr(conversations_db, 'prepare_conversation_for_read', lambda data, uid, **_: data)
    return Store


def counts():
    return {
        r: cache.READS.labels(r)._value.get() for r in ('hit', 'miss', 'fenced', 'unfenced', 'off')
    }  # pyright: ignore


def read(mode: bool | str = True):
    row = conversations_db.get_conversation('u', 'c', cache=mode)  # pyright: ignore[reportArgumentType]
    assert row is not None
    return row


def moved(before):
    return {r: n - before[r] for r, n in counts().items() if n != before[r]}


def update(path=DOC):
    return Write(update=Document(name=path, fields={}))


def test_repeated_display_reads_reach_firestore_once(firestore):
    before = counts()
    first = conversations_db.get_conversation('u', 'c', cache=True)
    second = conversations_db.get_conversation('u', 'c', cache=True)
    assert firestore.reads == 1 and first == second
    assert moved(before) == {'miss': 1, 'hit': 1}


def test_a_hit_is_a_private_copy(firestore):
    first = read()
    first['title'] = 'mutated by a caller'
    first['transcript_segments'][0]['text'] = 'mutated nested'
    second = read()
    second['transcript_segments'].append({'text': 'appended'})
    third = conversations_db.get_conversation('u', 'c', cache=True)
    assert third == {'id': 'c', 'title': 'first', 'transcript_segments': [{'text': 'hello'}]}
    assert firestore.reads == 1


def test_reads_that_guard_writes_never_use_the_cache(firestore):
    conversations_db.get_conversation('u', 'c', cache=True)
    conversations_db.get_conversation('u', 'c')  # the default: every validation before a write
    conversations_db.get_conversation('u', 'c', include_transcript_decode_status=True, cache=True)
    conversations_db.get_conversation('u', 'c', firestore_client=object(), cache=True)
    assert firestore.reads == 4


def test_fill_reads_firestore_and_refreshes_the_entry(firestore):
    conversations_db.get_conversation('u', 'c', cache=True)
    firestore.row = {**firestore.row, 'title': 'second'}
    assert read('fill')['title'] == 'second'
    assert read()['title'] == 'second'
    assert firestore.reads == 2


def test_a_missing_conversation_is_never_cached(firestore):
    firestore.row = None
    assert conversations_db.get_conversation('u', 'c', cache=True) is None
    assert conversations_db.get_conversation('u', 'c', cache=True) is None
    assert firestore.reads == 2


@pytest.mark.parametrize(
    'path',
    [
        DOC,
        DOC + '/photos/p1',  # a photo of the conversation changes get_conversation's photos
    ],
)
def test_a_local_write_fences_the_entry(firestore, path):
    conversations_db.get_conversation('u', 'c', cache=True)
    cache.fence_writes([update(path)])
    firestore.row = {**firestore.row, 'title': 'written'}
    assert read()['title'] == 'written'
    assert firestore.reads == 2


def test_writes_elsewhere_keep_the_entry(firestore):
    conversations_db.get_conversation('u', 'c', cache=True)
    cache.fence_writes(
        [
            update('projects/p/databases/(default)/documents/users/u/conversations/other'),
            update('projects/p/databases/(default)/documents/users/other/conversations/c'),
            update('projects/p/databases/(default)/documents/users/u'),
        ]
    )
    conversations_db.get_conversation('u', 'c', cache=True)
    assert firestore.reads == 1


def test_an_unreadable_write_fences_everything(firestore):
    conversations_db.get_conversation('u', 'c', cache=True)
    cache.fence_writes([object()])
    conversations_db.get_conversation('u', 'c', cache=True)
    assert firestore.reads == 2


def test_a_read_that_raced_a_write_never_stores():
    before = counts()
    _, token = cache.begin('u', 'c')
    cache.fence_writes([update()])  # the write lands while the read is in flight
    cache.store('u', 'c', token, {'id': 'c', 'title': 'old'})
    assert cache.begin('u', 'c')[0] is None
    assert moved(before) == {'fenced': 1}


def test_a_fence_on_another_conversation_does_not_refuse_this_read():
    _, token = cache.begin('u', 'c')
    cache.fence_writes([update('projects/p/databases/(default)/documents/users/u/conversations/other')])
    cache.store('u', 'c', token, {'id': 'c'})
    assert cache.begin('u', 'c')[0] == {'id': 'c'}


def test_evicted_fences_still_refuse_older_reads(monkeypatch):
    monkeypatch.setattr(cache, 'MAX_FENCES', 2)
    _, token = cache.begin('u', 'c')
    cache.fence_writes([update()])
    for name in ('x', 'y', 'z'):  # push c's fence out of the bounded map
        cache.fence_writes([update(f'projects/p/databases/(default)/documents/users/u/conversations/{name}')])
    cache.store('u', 'c', token, {'id': 'c'})
    assert cache.begin('u', 'c')[0] is None


@pytest.mark.parametrize('fails', [False, True])
def test_the_write_probe_fences_before_and_after_the_commit(fails):
    events = []

    def commit(client, request=None, **_):
        events.append(('rpc', cache.begin('u', 'c')[0]))
        if fails:
            raise RuntimeError('commit failed')
        return None

    cache.store('u', 'c', cache.begin('u', 'c')[1], {'id': 'c', 'title': 'old'})
    wrapped = probe._wrap(commit, partial=False)  # pyright: ignore[reportPrivateUsage]
    request = {'writes': [update()]}
    if fails:
        with pytest.raises(RuntimeError):
            wrapped(object(), request)
    else:
        wrapped(object(), request)
    # Fenced before the RPC (it saw no entry), and nothing the RPC window stored survives it.
    assert events == [('rpc', None)]
    assert cache.begin('u', 'c')[0] is None


def test_entries_expire(firestore, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(cache.time, 'monotonic', lambda: clock[0])
    conversations_db.get_conversation('u', 'c', cache=True)
    clock[0] += cache.DEFAULT_TTL_SECONDS - 0.01
    conversations_db.get_conversation('u', 'c', cache=True)
    clock[0] += 0.02
    conversations_db.get_conversation('u', 'c', cache=True)
    assert firestore.reads == 2


@pytest.mark.parametrize('value,expected', [('5', 5.0), ('60', 15.0), ('-1', 0.0), ('nan', 5.0), ('x', 5.0)])
def test_ttl_is_clamped(monkeypatch, value, expected):
    monkeypatch.setenv(cache.TTL_ENV, value)
    assert cache.ttl_seconds() == expected


def test_size_is_bounded(monkeypatch):
    monkeypatch.setattr(cache, 'MAX_ENTRIES', 2)
    for cid in ('a', 'b', 'c'):
        cache.store('u', cid, cache.begin('u', cid)[1], {'id': cid})
    assert cache.begin('u', 'a')[0] is None  # least recently used, evicted
    assert cache.begin('u', 'c')[0] == {'id': 'c'}


@pytest.mark.parametrize(
    'arrange',
    [
        pytest.param(lambda m: m.setenv(cache.ENV, 'off'), id='kill_switch'),
        pytest.param(lambda m: m.setenv(cache.TTL_ENV, '0'), id='zero_ttl'),
        pytest.param(lambda m: m.setattr(probe, '_installed', False), id='no_write_probe'),
    ],
)
def test_off_every_read_reaches_firestore(firestore, monkeypatch, arrange):
    arrange(monkeypatch)
    before = counts()
    conversations_db.get_conversation('u', 'c', cache=True)
    conversations_db.get_conversation('u', 'c', cache=True)
    assert firestore.reads == 2
    assert moved(before) == {'off': 2}


def test_a_delete_on_another_instance_ends_the_hit(firestore):
    """Panel F1: instance B deletes (bumping the epoch); instance A's next display read goes to Firestore."""
    read()
    EPOCH[('u', 'c')] = 'n:1'  # conversation_epoch bumped by the delete on another instance
    firestore.row = None
    assert conversations_db.get_conversation('u', 'c', cache=True) is None
    assert firestore.reads == 2


@pytest.mark.parametrize('state', ['pending', 'error'])
def test_an_unreadable_or_pending_epoch_never_hits_or_stores(firestore, monkeypatch, state):
    from database import conversation_epoch

    def observe(uid, cid):
        return conversation_epoch.EpochObservation(value='n:0', **{state: True})

    read()  # stored under the healthy epoch 'n:0'
    monkeypatch.setattr(cache, '_epoch', REAL_EPOCH)
    monkeypatch.setattr(conversation_epoch, 'observe', observe)
    before = counts()
    read()
    read()
    assert firestore.reads == 3
    assert moved(before) == {'unfenced': 2}


def test_a_redis_failure_reads_firestore(firestore, monkeypatch):
    from database import conversation_epoch

    def down(uid, cid):
        raise ConnectionError('redis down')

    monkeypatch.setattr(cache, '_epoch', REAL_EPOCH)
    monkeypatch.setattr(conversation_epoch, 'observe', down)
    read()
    read()
    assert firestore.reads == 2


def test_only_get_routes_opt_in():
    """Every ``display_only`` / ``fill_cache`` read sits in a ``@router.get`` handler: no read that guards a write
    (PATCH, POST, DELETE) can be served from the cache."""
    import ast
    from pathlib import Path

    source = Path(conversations_db.__file__).parents[1] / 'routers' / 'conversations.py'
    tree = ast.parse(source.read_text())
    opted = []
    for function in ast.walk(tree):
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        methods = {
            decorator.func.attr
            for decorator in function.decorator_list
            if isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute)
        }
        for call in ast.walk(function):
            if isinstance(call, ast.Call) and any(k.arg in {'display_only', 'fill_cache'} for k in call.keywords):
                opted.append((function.name, methods))
    assert len(opted) >= 6
    assert all(methods == {'get'} for _, methods in opted), opted
