"""SCA-7612: Go's ordinary sync speech is debited to the usage ledger once."""

from datetime import datetime, timezone
import threading

from google.cloud import firestore
import pytest

from database import batch_pipeline_backfill_usage as backfill_usage
from database import llm_usage, monthly_usage_totals
from utils import subscription
from utils.batch_pipeline import go_usage, go_session_intake

NOW = datetime(2026, 12, 15, 12, 30, tzinfo=timezone.utc)
LOCK = threading.RLock()


class Doc:
    def __init__(self, store, path):
        self.store, self.path = store, path

    def collection(self, name):
        return Coll(self.store, f'{self.path}/{name}')

    def get(self, *args, **kwargs):
        data = self.store.data.get(self.path)
        return type('Snap', (), {'to_dict': lambda _: dict(data) if data is not None else None})()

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

    def collection(self, name):
        return Coll(self, name)

    def write(self, path, data, merge):
        current = self.data.setdefault(path, {}) if merge else {}
        self.data[path] = merged(current, data)


def merged(current, data):
    out = dict(current)
    for key, value in data.items():
        if isinstance(value, firestore.Increment):
            out[key] = out.get(key, 0) + value.value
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
    return store


def seconds_on(store, uid='u', period='2026-12'):
    return (
        store.data.get(f'users/{uid}/monthly_usage_totals/{period}', {})
        .get('totals', {})
        .get('transcription_seconds', 0)
    )


def publish(store, periods, uid='u'):
    return go_usage.publish_owner(uid, now=NOW, client=store, usage=lambda _: periods)


def test_a_repeated_publish_debits_nothing_more(ledger):
    assert publish(ledger, {'2026-12': 600.9}) == 600
    assert publish(ledger, {'2026-12': 600.9}) == 0
    assert publish(ledger, {'2026-12': 700}) == 100
    assert seconds_on(ledger) == 700
    assert ledger.data['users/u/monthly_usage_totals/2026-12']['go_published_seconds'] == 700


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
    assert publish(ledger, {'bad': 5, '2026-12': float('nan'), '2026-11': -1}) == 0
    assert not ledger.data


def test_the_ops_kill_stops_publishing(ledger, monkeypatch):
    monkeypatch.setenv('BATCH_GO_USAGE_PUBLISH_ENABLED', 'false')
    assert publish(ledger, {'2026-12': 300}) == 0 and not ledger.data


# Python used 200 of the 300 free minutes and Go 100: whatever has been published, Go gets nothing more.
@pytest.mark.parametrize('published', [0, 3000, 6000])
def test_the_edge_signs_what_was_left_before_go_work(published):
    usage = {'transcription_seconds': 12000 + published, 'go_published_seconds': published}
    allowance = subscription._monthly_allowance('u', 18000, usage, None)
    seconds, _ = go_session_intake.allowance_claim(allowance, '2026-12') or (0, '')
    # Fully published, the edge itself sees no minutes left and signs nothing; otherwise it signs what
    # was left before Go's work, and Go's own 6000 seconds take all of it.
    assert seconds == (6000 if published < 6000 else 0)
    assert max(0, seconds - 6000) == 0
