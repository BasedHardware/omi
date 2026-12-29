"""The saver may never spend more than David's daily limit, whatever restarts or fails."""

from datetime import datetime, timezone
from threading import Event
from types import SimpleNamespace

import pytest
from google.auth.credentials import AnonymousCredentials
from google.cloud import storage
from requests.adapters import HTTPAdapter

from scripts import go_session_audio_worker as worker
from utils.batch_pipeline import audio_saver_budget as budget

DEC_25 = datetime(2026, 12, 25, tzinfo=timezone.utc).timestamp()
DAY = 86400


class Clock:
    def __init__(self, monkeypatch, wall=DEC_25):
        self.now, self.wall = 1000.0, wall
        monkeypatch.setattr(budget, 'monotonic', lambda: self.now)
        monkeypatch.setattr(budget, 'time', lambda: self.wall + self.now - 1000)
        monkeypatch.setattr(worker, 'monotonic', lambda: self.now)


class Stop(Event):
    """Waiting moves the clock, and the pod is removed once its time is over."""

    def __init__(self, clock, until):
        super().__init__()
        self.clock, self.until = clock, until

    def is_set(self):
        return self.clock.now >= self.until

    def wait(self, seconds=None):
        self.clock.now = self.until if seconds is None else self.clock.now + seconds


def spend_a_day(monkeypatch, clock, *, replicas=1, save_usd=0.004, restart_after=None, stop_usd=None):
    """What one pod is charged in a day when there is always more to save and saving itself takes no time."""
    total, end = 0.0, clock.now + DAY
    monkeypatch.setattr(worker.go_session, 'claim_audio', lambda limit: ([('u', str(i)) for i in range(8)], False))
    while clock.now < end:
        spending = budget.Budget(replicas, stop_usd)

        def save(uid, session, **kwargs):
            spending.record_request('write', save_usd)
            return {'stored': 1, 'saved': 1}

        monkeypatch.setattr(worker.go_session_audio, 'save', save)
        worker.run(Stop(clock, min(end, clock.now + (restart_after or DAY))), spending, trial=stop_usd is not None)
        total += spending.total
        if spending.exhausted():
            break  # A trial's Job is not replaced.
    return total


@pytest.mark.parametrize('replicas', [1, 3])
def test_a_day_never_costs_more_than_the_limit(monkeypatch, replicas):
    total = replicas * spend_a_day(monkeypatch, Clock(monkeypatch), replicas=replicas)
    assert 29.5 < total <= 30.1


def test_the_limit_drops_to_20_after_january_11(monkeypatch):
    last_day = datetime(2027, 1, 11, tzinfo=timezone.utc).timestamp()
    assert 29.5 < spend_a_day(monkeypatch, Clock(monkeypatch, last_day)) <= 30.1
    assert 19.5 < spend_a_day(monkeypatch, Clock(monkeypatch, last_day + DAY)) <= 20.1


@pytest.mark.parametrize('seconds', [61, 300, 3600])
def test_restarts_never_raise_the_limit(monkeypatch, seconds):
    assert spend_a_day(monkeypatch, Clock(monkeypatch), restart_after=seconds) <= 30.1


def test_idle_time_is_not_saved_up(monkeypatch):
    clock = Clock(monkeypatch)
    spending = budget.Budget(1)
    clock.now += DAY
    assert spending.wait_seconds() == 0
    spending.charge('write', 1.0)
    assert spending.wait_seconds() == pytest.approx(1 / spending.rate())


def test_a_trial_stops_at_its_total(monkeypatch):
    clock = Clock(monkeypatch)
    assert 2 <= spend_a_day(monkeypatch, clock, stop_usd=2.0) < 2.01
    assert clock.now < DAY / 10  # The process ends by itself, about 1.6 hours in.


def test_a_failed_save_and_a_hand_back_are_charged(monkeypatch):
    clock = Clock(monkeypatch)
    spending = budget.Budget(1)
    results = iter([ValueError('private'), {'handed_back': 1}])

    def save(uid, session, **kwargs):
        result = next(results)
        if isinstance(result, Exception):
            raise result
        kwargs["before_hand_back"]()
        return result

    monkeypatch.setattr(worker.go_session, 'claim_audio', lambda limit: ([('u', 'a'), ('u', 'b')], False))
    monkeypatch.setattr(worker.go_session_audio, 'save', save)
    stop = Stop(clock, clock.now + 100)
    worker.run(stop, spending)
    assert spending.total == pytest.approx(
        2 * budget.SAVE + budget.HANDED_BACK + (spending.seen - 1000) * budget.POD_HOUR_USD / 3600
    )


def test_a_write_the_meter_missed_stops_the_pod(monkeypatch):
    clock = Clock(monkeypatch)
    monkeypatch.setattr(worker.go_session, 'claim_audio', lambda limit: ([('u', 'a')], False))
    monkeypatch.setattr(worker.go_session_audio, 'save', lambda uid, session, **kwargs: {'stored': 1, 'saved': 1})
    with pytest.raises(RuntimeError):
        worker.run(Stop(clock, clock.now + DAY), budget.Budget(1))


def test_the_real_client_is_metered(monkeypatch):
    """Every request of the storage library passes the one place that is metered, refused writes included."""
    statuses = iter([200, 412, 200, 200, 204])

    def send(_adapter, request, **_options):
        from requests import Response

        response = Response()
        response.status_code, response.request, response.url = next(statuses), request, request.url
        response._content = b'{"items": []}'
        response.headers['Content-Type'] = 'application/json'
        return response

    monkeypatch.setattr(HTTPAdapter, 'send', send)
    spending = budget.Budget(1)
    monkeypatch.setattr(HTTPAdapter, 'send', HTTPAdapter.send)  # Restores the class after ``meter_storage``.
    spending.meter_storage()
    charged = []
    monkeypatch.setattr(spending, 'charge', lambda kind, usd: charged.append((kind, usd)))
    bucket = storage.Client(project='p', credentials=AnonymousCredentials()).bucket('b')
    blob = bucket.blob('chunks/u/c/1.opus')
    blob.metadata = {'canonical': 'false'}
    blob.upload_from_string(b'x' * 1000, if_generation_match=0)
    with pytest.raises(Exception, match='412'):
        bucket.blob('chunks/u/c/1.opus').upload_from_string(b'x' * 1000, if_generation_match=0)
    bucket.blob('chunks/u/c/1.opus').reload(retry=None)
    list(bucket.client.list_blobs(bucket, prefix='chunks/u/c/'))
    bucket.blob('chunks/u/c/1.opus').delete()
    assert [kind for kind, _ in charged] == ['write', 'write', 'read', 'list'] and spending.requests == 4
    for kind, usd in charged[:2]:
        assert budget.CLASS_A + 1000 * budget.STORED_BYTE <= usd < budget.CLASS_A + 2000 * budget.STORED_BYTE
    assert [usd for _, usd in charged[2:]] == [budget.CLASS_B, budget.CLASS_A]


def test_only_storage_costs(monkeypatch):
    assert budget.storage_cost('POST', 'https://oauth2.googleapis.com/token', 900) is None
    assert budget.storage_cost('GET', 'http://metadata.google.internal/computeMetadata/v1/', 0) is None


def test_a_pod_without_its_share_does_not_start():
    with pytest.raises(ValueError):
        budget.Budget(0)


@pytest.mark.parametrize('limit', [30, 20])
def test_six_pods_crashes_bad_replica_count_and_wall_clock_jumps(monkeypatch, limit):
    clock = Clock(monkeypatch)
    compute = 6 * 24 * budget.POD_HOUR_USD
    available = round((limit - compute) * 1000)

    def grant():
        nonlocal available
        if not available:
            return 0
        available -= 1
        return int(1000 + DAY - clock.now)

    pods = [budget.Budget(1, reserve=grant) for _ in range(6)]
    charged = 0
    for second in range(DAY):
        clock.now = 1000 + second
        if second % 317 == 0:
            pods[second % 6] = budget.Budget(1, reserve=grant)
            clock.wall += (-1 if second % 2 else 1) * 30 * DAY
        try:
            pods[second % 6].charge('write', 0.0004)
        except budget.DailyStop:
            break
        charged += 400
    assert available == 0 and charged / 1e6 + compute <= limit
    clock.now = 1000 + DAY
    for pod in pods:
        with pytest.raises(budget.DailyStop):
            pod.charge('read', budget.CLASS_B)


def test_a_denied_grant_stops_before_storage_send(monkeypatch):
    Clock(monkeypatch)
    spending = budget.Budget(6, reserve=lambda: 0)
    calls = []
    monkeypatch.setattr(HTTPAdapter, 'send', lambda *args, **kwargs: calls.append(1))
    spending.meter_storage()
    bucket = storage.Client(project='p', credentials=AnonymousCredentials()).bucket('b')
    with pytest.raises(budget.DailyStop):
        bucket.blob('chunks/one.opus').upload_from_string(b'x', if_generation_match=0, retry=None)
    assert not calls and spending.requests == 0 and spending.writes == 0


def test_compute_that_reaches_the_trial_limit_stops_the_next_save(monkeypatch):
    clock = Clock(monkeypatch)
    spending = budget.Budget(1, 2 * budget.POD_HOUR_USD)
    stop = Stop(clock, clock.now + DAY)
    clock.now += 3600
    assert worker._paid(stop, spending) is True
    clock.now += 3600  # Nothing was saved, but the pod ran.
    assert worker._paid(stop, spending) is False
