"""SCA-7612: Go's ordinary sync speech is debited to the usage ledger once."""

from datetime import datetime, timezone
import threading

from google.cloud import firestore
import pytest

from database import batch_pipeline_backfill_usage as backfill_usage
from database import llm_usage, monthly_usage_totals
from utils import subscription
from utils.batch_pipeline import go_uncounted, go_usage, go_session_intake
from utils.sync import cap_hold_reservations

NOW = datetime(2026, 12, 15, 12, 30, tzinfo=timezone.utc)
LOCK = threading.RLock()


class Doc:
    def __init__(self, store, path):
        self.store, self.path = store, path

    def collection(self, name):
        return Coll(self.store, f'{self.path}/{name}')

    def get(self, *args, **kwargs):
        data = self.store.data.get(self.path)
        version = self.store.versions.get(self.path, 0)
        return type(
            'Snap', (), {'update_time': version, 'to_dict': lambda _: dict(data) if data is not None else None}
        )()

    def update(self, data, *, option):
        with LOCK:
            if option != self.store.versions.get(self.path, 0):
                raise go_usage.FailedPrecondition('cursor changed')
            self.set(data, merge=True)

    def set(self, data, merge=False):
        self.store.write(self.path, data, merge)

    @property
    def id(self):
        return self.path.rsplit('/', 1)[-1]


class Coll:
    def __init__(self, store, path):
        self.store, self.path = store, path

    def document(self, name):
        return Doc(self.store, f'{self.path}/{name}')


class Store:
    def __init__(self):
        self.data = {}
        self.versions = {}

    def write_option(self, *, last_update_time):
        return last_update_time

    def collection(self, name):
        return Coll(self, name)

    def write(self, path, data, merge):
        current = self.data.setdefault(path, {}) if merge else {}
        self.data[path] = merged(current, data)
        self.versions[path] = self.versions.get(path, 0) + 1


def merged(current, data):
    out = dict(current)
    for key, value in data.items():
        if isinstance(value, firestore.Increment):
            out[key] = out.get(key, 0) + value.value
        elif value is firestore.DELETE_FIELD:
            out.pop(key, None)
        elif isinstance(value, dict):
            out[key] = merged(out.get(key, {}), value)
        else:
            out[key] = value
    return out


@pytest.fixture
def ledger(monkeypatch):
    store = Store()

    class Tx:
        def get(self, ref):
            return ref.get()

        def set(self, ref, data, merge=False):
            ref.set(data, merge)

    def publish(client, uid, write):
        with LOCK:  # a transaction is serial, as Firestore's is for one document
            return write(Tx())

    monkeypatch.setattr(backfill_usage, 'publish', publish)
    monkeypatch.setattr(llm_usage, 'resolve_usage_plan_id', lambda *a, **k: 'basic')
    original_get = Doc.get
    monkeypatch.setattr(Doc, 'get', lambda self, *a, transaction=None, **k: original_get(self, *a))
    # Most tests are about an owner whose starting point was recorded before any of this speech.
    for uid in ('u', 'secret-owner'):
        store.data[f'users/{uid}/go_usage_cursor/start'] = {'followed_at': NOW}
    return store


def seconds_on(store, uid='u', period='2026-12'):
    return (
        store.data.get(f'users/{uid}/monthly_usage_totals/{period}', {})
        .get('totals', {})
        .get('transcription_seconds', 0)
    )


def publish(store, periods, uid='u', fresh=None, metered=None):
    reply = {'periods': periods, 'fresh': fresh or {}, 'metered': metered or {}}
    return go_usage.publish_owner(uid, now=NOW, client=store, usage=lambda _: reply)


def test_a_repeated_publish_debits_nothing_more(ledger):
    assert publish(ledger, {'2026-12': 600.9}) == 600
    assert publish(ledger, {'2026-12': 600.9}) == 0
    assert publish(ledger, {'2026-12': 700}) == 100
    assert seconds_on(ledger) == 700
    assert 'go_published_seconds' not in ledger.data['users/u/monthly_usage_totals/2026-12']  # nothing was claimed


def test_two_publishers_at_once_debit_once(ledger):
    barrier = threading.Barrier(2)
    results = []

    def run():
        barrier.wait()
        results.append(publish(ledger, {'2026-12': 300}))

    threads = [threading.Thread(target=run) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results) == [0, 300] and seconds_on(ledger) == 300


def test_a_publish_that_lost_its_acknowledgement_is_not_repeated(ledger):
    assert publish(ledger, {'2026-12': 300}) == 300
    # The caller crashed after the transaction committed and runs again.
    assert publish(ledger, {'2026-12': 300}) == 0 and seconds_on(ledger) == 300


def test_each_month_is_debited_into_its_own_month(ledger):
    assert publish(ledger, {'2026-11': 100, '2026-12': 50}) == 150
    assert seconds_on(ledger, period='2026-11') == 100 and seconds_on(ledger) == 50
    assert ledger.data['users/u/hourly_usage/2026-11-30-23']['year'] == 2026
    assert 'users/u/hourly_usage/2026-12-15-12' in ledger.data


def test_an_erased_owner_starts_over_without_a_negative_or_repeated_debit(ledger):
    publish(ledger, {'2026-12': 500})
    assert publish(ledger, {'2026-12': 20}) == 0  # Go's number fell: nothing negative, cursor follows
    assert ledger.data['users/u/go_usage_cursor/2026-12']['seconds'] == 20
    assert publish(ledger, {'2026-12': 70}) == 50  # only new speech
    assert seconds_on(ledger) == 550


def test_no_route_or_bad_numbers_debit_nothing(ledger):
    assert go_usage.publish_owner('u', now=NOW, client=ledger, usage=lambda _: None) == 0
    before = dict(ledger.data)
    assert publish(ledger, {'bad': 5, '2026-12': float('nan'), '2026-11': -1}) == 0
    assert ledger.data == before


@pytest.mark.parametrize('value', ['false', 'off', '0', '', 'flase', 'yes'])
@pytest.mark.parametrize('mode', ['', 'serve'])  # the capture-coverage parser reads unknown values as on
def test_anything_but_true_stops_every_debit(ledger, meter, monkeypatch, value, mode):
    monkeypatch.setenv('CAPTURE_COVERAGE_MODE', mode)
    monkeypatch.setenv('BATCH_GO_USAGE_PUBLISH_ENABLED', value)
    assert publish(ledger, {'2026-12': 300}, fresh={'2026-12': 300}) == 0
    assert billed(ledger) == {} and meter == []


def billed(store):
    """Everything written outside the publisher's own cursors."""
    return {path: data for path, data in store.data.items() if '/go_usage_cursor/' not in path}


def test_the_first_publish_records_a_starting_point_and_debits_nothing_before_it(ledger, meter):
    past = {'2026-11': 7200, '2026-12': 40 * 3600}
    assert publish(ledger, past, uid='new', fresh=past, metered=past) == 0
    assert billed(ledger) == {} and meter == []
    now = {'2026-11': 7200, '2026-12': 40 * 3600 + 60}
    assert publish(ledger, now, uid='new', fresh=now, metered=now) == 60
    totals = ledger.data['users/new/monthly_usage_totals/2026-12']
    assert totals['totals']['transcription_seconds'] == 60 and totals['go_published_seconds'] == 60
    assert meter == [(60000, 'sync_fresh', 'go:2026-12:1:fresh')]
    # A month the owner had no speech in before counts from its first second.
    assert publish(ledger, {**now, '2027-01': 30}, uid='new') == 30


def test_speech_settled_while_publishing_was_off_is_never_debited(ledger, meter, monkeypatch):
    def at(total):
        return {'2026-12': total}

    assert publish(ledger, at(100), fresh=at(100), metered=at(100)) == 100
    monkeypatch.setenv('BATCH_GO_USAGE_PUBLISH_ENABLED', 'false')
    before = billed(ledger)
    for total in (5000, 90000, 90000):  # deliveries keep arriving while it is off
        assert publish(ledger, at(total), fresh=at(total), metered=at(total)) == 0
    assert billed(ledger) == before and len(meter) == 1
    monkeypatch.setenv('BATCH_GO_USAGE_PUBLISH_ENABLED', 'true')
    assert publish(ledger, at(90000), fresh=at(90000), metered=at(90000)) == 0
    assert publish(ledger, at(90010), fresh=at(90010), metered=at(90010)) == 10
    assert seconds_on(ledger) == 110
    assert ledger.data['users/u/monthly_usage_totals/2026-12']['go_published_seconds'] == 110
    assert [ms for ms, *_ in meter] == [100000, 10000]


def test_a_meter_step_left_before_publishing_went_off_is_dropped_not_replayed_later(ledger, meter, monkeypatch):
    with monkeypatch.context() as broken:
        broken.setattr(go_usage, '_record_fair_use', lambda *a: None)  # died before Redis
        assert publish(ledger, {'2026-12': 300}) == 300
    monkeypatch.setenv('BATCH_GO_USAGE_PUBLISH_ENABLED', 'false')
    publish(ledger, {'2026-12': 300})
    monkeypatch.setenv('BATCH_GO_USAGE_PUBLISH_ENABLED', 'true')
    assert publish(ledger, {'2026-12': 300}) == 0 and meter == []


def test_an_older_reading_never_moves_a_followed_cursor_down(ledger, monkeypatch):
    monkeypatch.setenv('BATCH_GO_USAGE_PUBLISH_ENABLED', 'false')
    publish(ledger, {'2026-12': 500})
    publish(ledger, {'2026-12': 300})  # a slower delivery that read Go earlier
    assert ledger.data['users/u/go_usage_cursor/2026-12']['seconds'] == 500


def test_a_slow_delivery_with_an_old_reading_never_causes_a_second_debit(ledger, meter):
    publish(ledger, {'2026-12': 500})  # read Go after the slow one did, and committed first
    replies = iter([{'periods': {'2026-12': 300}}, {'periods': {'2026-12': 500}}])
    assert go_usage.publish_owner('u', now=NOW, client=ledger, usage=lambda _: next(replies)) == 0
    assert publish(ledger, {'2026-12': 500}) == 0
    assert seconds_on(ledger) == 500 and [ms for ms, *_ in meter] == [500000]


def test_a_cursor_that_moved_since_it_was_read_is_never_pulled_down(ledger, meter, monkeypatch):
    publish(ledger, {'2026-12': 100})
    real = backfill_usage.publish

    def raced(client, uid, write):
        monkeypatch.setattr(backfill_usage, 'publish', real)
        publish(ledger, {'2026-12': 500})  # another delivery commits between the read and the transaction
        return real(client, uid, write)

    monkeypatch.setattr(backfill_usage, 'publish', raced)
    assert publish(ledger, {'2026-12': 300}) == 0
    assert publish(ledger, {'2026-12': 500}) == 0 and seconds_on(ledger) == 500


def test_erasure_takes_back_only_what_was_added_back(ledger):
    publish(ledger, {'2026-12': 1000}, uid='new', metered={'2026-12': 1000})  # the starting point adds nothing
    publish(ledger, {'2026-12': 1100}, uid='new', metered={'2026-12': 1100})
    publish(ledger, {'2026-12': 20}, uid='new', metered={'2026-12': 20})
    assert ledger.data['users/new/monthly_usage_totals/2026-12']['go_published_seconds'] == 20


# Python used 200 of the 300 free minutes and Go 100: whatever has been published, Go gets nothing more.
@pytest.mark.parametrize('published', [0, 3000, 6000])
def test_the_edge_signs_what_was_left_before_go_work(published):
    usage = {'transcription_seconds': 12000 + published, 'go_published_seconds': published}
    allowance = subscription._monthly_allowance('u', 18000, usage, None)
    seconds, _ = go_session_intake.allowance_claim(allowance, '2026-12') or (0, '')
    # What was left before Go's work is 6000 either way. Fully published, the edge itself sees nothing
    # left and signs a refusal; otherwise it signs the 6000, and Go's own 6000 reserved seconds take it all.
    assert seconds == (0 if published == 6000 else 6000)
    assert max(0, seconds - 6000) == 0


# A free owner whose uploads all went through Go still gets the whole 5 hours with publishing on.
@pytest.mark.parametrize('go_spent', [0, 4500, 9000, 17000])
def test_a_go_only_free_owner_keeps_the_full_allowance_with_publishing_on(go_spent):
    usage = {'transcription_seconds': go_spent, 'go_published_seconds': go_spent}
    allowance = subscription._monthly_allowance('u', 18000, usage, None)
    seconds, _ = go_session_intake.allowance_claim(allowance, '2026-12') or (0, '')
    assert seconds == 18000
    assert max(0, seconds - go_spent) == 18000 - go_spent


@pytest.fixture
def meter(monkeypatch):
    calls = []
    monkeypatch.setattr(
        go_usage.fair_use,
        'record_speech_ms',
        lambda uid, ms, source, idempotency_key=None, raise_on_error=False: calls.append((ms, source, idempotency_key)),
    )
    return calls


def test_fair_use_gets_fresh_and_backfill_once_and_only_new_work(ledger, meter):
    assert publish(ledger, {'2026-12': 600}, fresh={'2026-12': 200}) == 600
    assert publish(ledger, {'2026-12': 600}, fresh={'2026-12': 200}) == 0
    assert publish(ledger, {'2026-12': 700}, fresh={'2026-12': 200}) == 100
    assert meter == [
        (200000, 'sync_fresh', 'go:2026-12:1:fresh'),
        (400000, 'sync_backfill', 'go:2026-12:1:rest'),
        (100000, 'sync_backfill', 'go:2026-12:2:rest'),
    ]
    assert 'pending' not in ledger.data['users/u/go_usage_cursor/2026-12']


def test_a_crash_between_the_debit_and_the_meter_is_repaired_without_a_second_debit(ledger, meter, monkeypatch):
    real = go_usage.fair_use.record_speech_ms

    def broken(*args, **kwargs):
        raise RuntimeError('redis down')

    monkeypatch.setattr(go_usage.fair_use, 'record_speech_ms', broken)
    with pytest.raises(RuntimeError):
        publish(ledger, {'2026-12': 300}, fresh={'2026-12': 300})
    assert seconds_on(ledger) == 300 and ledger.data['users/u/go_usage_cursor/2026-12']['pending']
    monkeypatch.setattr(
        go_usage.fair_use, 'record_speech_ms', lambda *a, **k: meter.append((a[1], a[2], k['idempotency_key']))
    )
    assert publish(ledger, {'2026-12': 300}, fresh={'2026-12': 300}) == 0
    assert meter == [(300000, 'sync_fresh', 'go:2026-12:1:fresh')] and seconds_on(ledger) == 300


def test_past_months_are_never_put_into_the_meter(ledger, meter):
    assert publish(ledger, {'2026-11': 100}, fresh={'2026-11': 100}) == 100
    assert meter == []


@pytest.mark.parametrize('wrong', [1_797_984_000, 1e12])  # a Unix time; Go's stand-in for "no limit"
def test_a_total_no_month_can_hold_is_refused_and_logged_without_the_owner(ledger, meter, caplog, wrong):
    refused = go_usage.PUBLISHES.labels('refused')._value.get()
    assert publish(ledger, {'2026-11': 100, '2026-12': wrong}, uid='secret-owner') == 100  # the sane month still counts
    assert seconds_on(ledger, uid='secret-owner') == 0 and meter == []
    assert go_usage.PUBLISHES.labels('refused')._value.get() == refused + 1
    assert 'reason=impossible_total' in caplog.text and 'secret-owner' not in caplog.text


def test_publishes_are_counted_by_outcome(ledger, meter):
    def count(outcome):
        return go_usage.PUBLISHES.labels(outcome)._value.get()

    debited, unchanged = count('debited'), count('unchanged')
    publish(ledger, {'2026-12': 60})
    publish(ledger, {'2026-12': 60})
    assert (count('debited') - debited, count('unchanged') - unchanged) == (1, 1)


def test_only_seconds_reserved_under_the_claim_are_added_back_and_erasure_takes_them_back(ledger):
    totals = 'users/u/monthly_usage_totals/2026-12'
    publish(ledger, {'2026-12': 500}, metered={'2026-12': 300})  # 200 were funded: no add-back for them
    assert seconds_on(ledger) == 500 and ledger.data[totals]['go_published_seconds'] == 300
    publish(ledger, {'2026-12': 700}, metered={'2026-12': 400})
    assert ledger.data[totals]['go_published_seconds'] == 400
    # Erased: Go's reservations went too, so the add-back falls with them and new use starts clean.
    publish(ledger, {'2026-12': 20}, metered={'2026-12': 20})
    assert ledger.data[totals]['go_published_seconds'] == 20
    publish(ledger, {'2026-12': 120}, metered={'2026-12': 70})
    assert ledger.data[totals]['go_published_seconds'] == 70 and seconds_on(ledger) == 800


def test_what_go_has_not_charged_is_read_in_the_order_it_moves(ledger, monkeypatch):
    """A file that settles, or a debit, between two reads is counted twice and never left out."""
    read = []

    def waiting(uid):
        read.append('waiting')
        return {'2026-12': 100, '2026-11': 7.5}

    def usage(uid):
        read.append('usage')
        return {'periods': {'2026-12': 600.5, '2026-10': 50}, 'fresh': {}, 'metered': {}}

    monkeypatch.setattr(go_usage.go_session, 'waiting', waiting)
    monkeypatch.setattr(go_usage.go_session, 'usage', usage)
    ledger.data['users/u/go_usage_cursor/2026-12'] = {'seconds': 400}
    ledger.data['users/u/go_usage_cursor/2026-10'] = {'seconds': 90}  # Never less than nothing.
    assert go_uncounted.uncounted('u', client=ledger) == {'2026-12': 300.5, '2026-11': 7.5, '2026-10': 0}
    assert read == ['waiting', 'usage']


@pytest.mark.parametrize('silent', ['waiting', 'usage'])
def test_an_owner_go_does_not_answer_for_is_not_nothing(ledger, monkeypatch, silent):
    monkeypatch.setattr(go_usage.go_session, 'waiting', lambda _: None if silent == 'waiting' else {})
    monkeypatch.setattr(go_usage.go_session, 'usage', lambda _: None if silent == 'usage' else {'periods': {}})
    with pytest.raises(go_uncounted.UsageUnknown):
        go_uncounted.uncounted('u', client=ledger)


@pytest.mark.parametrize('reply', ['waiting', 'usage'])
@pytest.mark.parametrize(
    'months',
    [
        *({'2026-12': bad} for bad in (-3600, -0.1, float('nan'), float('inf'), True, '90', None, {})),
        *({bad: 90} for bad in ('2026-13', '2026-1', '2026-12-01', '', '٢٠٢٦-12', '0026-12')),
        {'2026-11': 90, '2026-12': -1},
    ],
    ids=str,
)
def test_numbers_that_are_none_are_no_answer(ledger, monkeypatch, reply, months):
    """A number below zero would be taken off the minutes that are still to be charged."""
    monkeypatch.setattr(go_usage.go_session, 'waiting', lambda _: months if reply == 'waiting' else {})
    monkeypatch.setattr(go_usage.go_session, 'usage', lambda _: {'periods': months if reply == 'usage' else {}})
    with pytest.raises(go_uncounted.UsageUnknown):
        go_uncounted.uncounted('u', client=ledger)


@pytest.mark.parametrize(
    ('reply', 'answer'),
    [
        ({'version': 1, 'waiting': {'2026-12': 90}}, {'2026-12': 90}),
        ({'version': 1, 'waiting': {}}, {}),
        (None, None),  # A workerd without the route answers 404.
        ({'version': 1}, None),
        ({'version': 2, 'waiting': {}}, None),
    ],
)
def test_only_a_complete_answer_about_what_waits_is_one(monkeypatch, reply, answer):
    asked = []
    monkeypatch.setattr(go_usage.go_session, '_call', lambda method, path, uid, **_: asked.append(path) or reply)
    assert go_usage.go_session.waiting('u') == answer and asked == ['/internal/batch/session-waiting']


@pytest.mark.parametrize(
    ('entries', 'open_there'),
    [
        (None, False),
        ({}, False),
        ({'a': {'batch_job_id': 'bp_1'}}, False),
        ({'a': {'batch_job_id': 'bp_1'}, 'b': {'batch_job_id': 'bp_go_2'}}, True),
    ],
)
def test_audio_over_the_cap_that_go_has_is_known(entries, open_there):
    store = Store()
    if entries is not None:
        cap_hold_reservations._ref('u', store).set({'entries': entries})
    assert go_uncounted.open_in_go('u', client=store) is open_there
