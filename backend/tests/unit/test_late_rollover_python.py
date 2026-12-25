"""Late audio of a split recording for people on the Python engine: a repair under a switch and a count of its own.

Through the upload route, the real Python admission and the real projector, on the fixtures of
``test_late_rollover.py`` and ``test_late_rollover_old_files.py``. Python intake is closed for held audio throughout
(BATCH_PIPELINE_PYTHON_INTAKE_REFUSE), as in production. Faked besides: the GPU and the language probe.
"""

from copy import deepcopy
from dataclasses import fields, make_dataclass
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
from unittest.mock import Mock

from google.cloud.firestore_v1.transforms import ArrayUnion
import pytest
import redis

from config import historical_tier, reliability_experiments, rollout_cohorts
from config.go_batch import GO_BATCH_BUCKET_PERCENT
from config.policy import resolve_batch_policy
from config.reliability_experiments import LATE_ROLLOVER_PYTHON_FLAG_KEY as PYTHON_SWITCH
from database import batch_pipeline_projection_protocol as protocol
from database import batch_pipeline_staging, sync_record_wait_cache
from database.batch_pipeline_privacy import privacy_owner_key
from routers import sync as router
from scripts import late_rollover_python_queue
from tests.unit.test_batch_pipeline_artifacts import ObjectClient
from tests.unit.test_late_rollover import LEFT_BEHIND, left_behind
from tests.support.late_rollover_borders import SWITCH
from tests.unit.test_late_rollover_old_files import (  # noqa: F401
    CID,
    DAY,
    NS,
    OLD_SWITCH,
    OWNER,
    PHONE,
    PUT_AWAY,
    ROWS,
    TARGET,
    UID,
    UNIT,
    V3,
    at,
    beside,
    client,
    deleted,
    deleted_session,
    late,
    linked,
    live_piece,
    made_by_go,
    old,
    refused,
    rollover,
    say,
    stored,
    unit,
    voice,
    world,
)
from utils.batch_pipeline import (
    artifact_policy,
    go_session_intake,
    intake,
    late_rollover,
    late_rollover_python,
    projection,
)
from utils.batch_pipeline.contracts import ProjectionBinding
from utils.observability import batch_rollout
from utils.other import storage
from utils.sync import legacy_dark

CLOSED = 'BATCH_PIPELINE_PYTHON_INTAKE_REFUSE'
HOUR = 3600
SPARE = late_rollover_python.SPARE_SECONDS
FENCE = legacy_dark.fence_decision


def counted(outcome='ok', reason='late_rollover'):
    return batch_rollout.python_intake(outcome, reason)._value.get()


@pytest.fixture
def python(old, world, monkeypatch):  # noqa: F811
    """The same recording two hours old, of an account that never had an owner row."""
    case, old.world = old, world
    case.switches.add(PYTHON_SWITCH)
    del case.rows[OWNER]
    # The account is outside the percent that moves to Go. One that Go owns already stays there.
    rollout_cohorts.configure_runtime_percent(
        lambda name, default: 0.0 if name == GO_BATCH_BUCKET_PERCENT else 100.0, lambda uid: 'dark', lambda: True
    )
    for name in ('BATCH_PIPELINE_ENABLED', 'BATCH_PIPELINE_LIVE_ADMISSION_ENABLED', CLOSED):
        monkeypatch.setenv(name, 'true')
    # The shared route fixture replaces these three. The last one stores files of the oldest format early.
    monkeypatch.setattr(legacy_dark, 'fence_decision', FENCE)
    monkeypatch.setattr(router, 'resolve_batch_policy', resolve_batch_policy)
    monkeypatch.setattr(router, 'archive_mobile_batch_raw_files', storage.archive_mobile_batch_raw_files)

    # The real artifact store over a bucket in memory: its reservations are what admission checks.
    case.objects = ObjectClient()
    monkeypatch.setattr(
        intake,
        'artifacts_for',
        lambda store: artifact_policy.create_artifact_store(store, case.objects, 'omi-staging-test', b's' * 32),
    )

    async def classify(*args):
        proof = dict(language='en', parakeet_safe=True, evidence='audio_lid', confidence=1.0, probe_seconds=0.0)
        return SimpleNamespace(**proof), None

    monkeypatch.setattr(intake, '_classify_unit', classify)

    async def loud(item, wav):
        return None

    monkeypatch.setattr(intake, 'silence_duration', loud)

    # A test may lose or replace the answer of the admission.
    world.accept = router.accept_batch_upload
    monkeypatch.setattr(router, 'accept_batch_upload', lambda **kwargs: world.accept(**kwargs))
    case.webhooks, case.log = Mock(), []
    monkeypatch.setattr(projection, 'dispatch_batch_realtime_webhooks', case.webhooks)

    recorded = case.place

    def place(age, *, expired=False):
        """Four seconds of the file are in the recording, with a finished unit and with words."""
        recorded(age, expired=expired)
        if not expired:
            binding = dict(source='omi', client_device_id=PHONE, native_record=True)
            case.rows[UNIT].update(owner_key=privacy_owner_key(UID), merge_pending=False, projection_binding=binding)
        # Without this the projector's search by time would find no conversation at all.
        case.rows[TARGET]['created_at'] = case.rows[TARGET]['started_at']
        say(case, (0, 4))

    case.place = place
    case.place(7200)
    return case


def day(case):
    """The seconds of late speech that count against the person today."""
    return sum(float(case.redis.get(key)) for key in case.redis.keys('sync:late_rollover:speech:*'))


def moved(case, engine, epoch):
    """An operator or the ramp moves the account."""
    case.rows[OWNER] = dict(batch_engine=engine, batch_engine_epoch=epoch, go_batch_external=True)


def units(case):
    """What Python was given for this repair, in the order of the recording."""
    rows = [
        dict(row, id=path[-1])
        for path, row in case.rows.items()
        if path[0] == NS + '_jobs' and (row.get('projection_binding') or {}).get('own_run')
    ]
    return sorted(rows, key=lambda row: row['capture_at'])


def sent(case):
    """When the units start and how long they are, in seconds from the start of the file."""
    return [(row['capture_at'] - case.start, row['duration_seconds']) for row in units(case)]


def project(case, unit_id, clock=None, spoken=(0, 4)):
    """One unit through the real projector. Its words, the audio and the enrichment after it are not under test."""
    payload = {
        'speech_seconds': 4,
        'speech_spans': [dict(start=spoken[0], end=spoken[1])],
        'words': [{'word': 'What only the phone had.', 'timestamp': list(spoken)}],
        'diarization': {'turns': [dict(start=spoken[0], end=spoken[1], speaker='SPEAKER_00')]},
    }
    projector = projection.Projector(
        case.world.store,
        lambda item, *a, **kw: dict(payload, audio_seconds=item.duration_seconds),
        fetch_audio=Mock(side_effect=AssertionError),
        clock=lambda: clock or case.start + 7200,
    )
    projector.finish_part = Mock()
    projector._finish = lambda *a, **kw: None
    before = {path: dict(row) for path, row in case.rows.items()}
    projector.project(unit_id)
    for path, row in case.rows.items():
        for name, value in row.items():
            if isinstance(value, ArrayUnion):  # the strict fake keeps these as they are
                kept = before.get(path, {}).get(name) or []
                row[name] = [*kept, *(entry for entry in value.values if entry not in kept)]
    return case.rows[(NS + '_results', unit_id)].get('projection')


def transcribed(case, unit_id):
    """The GPU has listened to one unit, and the ordered log has its result."""
    result = {'outcome': 'success', 'result_uri': 'gs://synthetic/result#1'}
    job = case.rows[(NS + '_jobs', unit_id)]
    job.update(state='committed', result=result, requires_compute_admission=False)
    case.rows[(NS + '_results', unit_id)] = {
        'protocol_version': 1,
        'segment_id': unit_id,
        'owner_key': privacy_owner_key(UID),
        'capture_at': job['capture_at'],
        'previous_segment_id': case.log[-1] if case.log else None,
        'result': result,
        'projection_state': 'pending',
    }
    case.log.append(unit_id)


def hear(case, **options):
    """Everything is transcribed, and the projector makes the conversation. Its ids."""
    for row in units(case):
        if row['state'] != 'committed':
            transcribed(case, row['id'])
            project(case, row['id'], **options)
    receipts = [case.rows[(NS + '_results', row['id'])].get('projection') for row in units(case)]
    return {receipt['conversation_id'] for receipt in receipts if receipt}


def kept_by_the_phone(case, outcome, *audio, **kwargs):
    """Today's refusal, and nothing of this repair was started or counted against the person."""
    before = len(units(case)), day(case), counted()
    refused(case, outcome, *audio, **kwargs)
    assert (len(units(case)), day(case), counted()) == before and not case.go.sent


OWNERS = {
    'no row': None,
    'no engine in the row': {'revision': 4},
    'python by name': {'batch_engine': 'python', 'batch_engine_epoch': 1},
}


@pytest.mark.parametrize('owner', OWNERS.values(), ids=OWNERS)
def test_only_the_missing_speech_becomes_a_conversation_of_its_own(python, owner):
    if owner is not None:
        python.rows[OWNER] = dict(owner)
    target, before = deepcopy(python.rows[TARGET]), (counted(), counted(reason='held_decode'))
    assert python.send() == 'python_sent'
    assert python.response.status_code == 202 and python.response.json()['status'] == 'queued'
    assert sent(python) == [(6, 24)] and not python.go.sent
    assert python.seconds == {'covered': 4.0, 'edge': 2.0, 'python_sent': 24.0} and day(python) == 24.0
    # Counted under its own name: the count that has to stay at zero does.
    assert (counted(), counted(reason='held_decode')) == (before[0] + 1, before[1])
    (made,) = hear(python)
    assert made != CID and python.rows[TARGET] == target
    row = python.rows[(*ROWS, made)]
    assert (row['source'], row['client_device_id']) == ('omi', PHONE)
    # Deleting either conversation erases the file.
    stored(python)
    assert linked(python) == {CID, made}


@pytest.mark.parametrize('marked', [True, False])
def test_only_the_mark_keeps_the_speech_out_of_a_conversation_next_to_it(python, marked):
    beside(python, 'near', begin=31, end=40, record_lane_owner=None, sync_content_revision=1, recording=False)
    say(python, (31, 35), key='near')
    near = deepcopy(python.rows[(*ROWS, 'near')])
    assert python.send() == 'python_sent'
    ((unit_id, job),) = [(row['id'], python.rows[(NS + '_jobs', row['id'])]) for row in units(python)]
    if not marked:
        del job['projection_binding']['own_run']
    transcribed(python, unit_id)
    receipt = project(python, unit_id, spoken=(20, 24))  # a second before the other conversation begins
    assert (receipt['conversation_id'] == 'near') is not marked and receipt['created'] is marked
    assert (python.rows[(*ROWS, 'near')] == near) is marked


@pytest.mark.parametrize('engine', ['to_go', 'go', 'to_python'])
def test_an_account_go_owns_or_hands_back_never_takes_this_way(python, engine):
    """The route read the owner before. If it changed since, or is on its way back, the phone keeps the audio."""

    def then_it_moves(name, uid):
        if name == PYTHON_SWITCH:  # asked after the route has read the owner
            moved(python, engine, 3)
        return name in python.switches

    reliability_experiments.configure_resolver(then_it_moves)
    kept_by_the_phone(python, 'changed')
    assert not python.originals()


def handbacks():
    """How often an upload tried to bring an account back from Go, whatever came of it."""
    counters = go_session_intake.GO_HANDBACK, batch_rollout.custody_conflict, batch_rollout.handback_error
    samples = [sample for counter in counters for metric in counter.collect() for sample in metric.samples]
    return sum(sample.value for sample in samples if sample.name.endswith('_total'))


@pytest.mark.parametrize('engine', ['to_go', 'to_python'])
def test_an_account_that_moves_after_the_last_check_is_not_taken_either(python, engine):
    """Only the admission itself sees it. The ordinary intake would finish the way back from Go and take the upload."""
    before = handbacks()
    # Live sound is looked at once before the files are stored, and once more after everything else.
    python.bucket.on_list = lambda: python.originals() and moved(python, engine, 1)
    kept_by_the_phone(python, 'admission_refused')
    assert python.rows[OWNER]['batch_engine'] == engine and handbacks() == before


@pytest.mark.parametrize('engine, outcome', [('to_go', ['old_sent']), ('go', ['old_sent']), ('to_python', [])])
def test_on_go_the_switch_does_nothing(python, engine, outcome):
    moved(python, engine, 3)
    python.place(50 * DAY, expired=True)
    python.asked_switches.clear()
    python.post()
    assert python.outcome() == outcome and not units(python) and not day(python)
    assert SWITCH in python.asked_switches or not outcome
    assert PYTHON_SWITCH not in python.asked_switches
    assert len(python.go.sent) == len(outcome)


def test_switched_off_nothing_is_read_or_counted(python):
    """The same answer from the same reads as before there was any repair, which is with both switches off."""

    def look(*switches):
        python.switches.clear(), python.switches.update(switches), python.queried.clear()
        python.world.client.transactions.clear()
        listed = []
        python.bucket.on_list = lambda: listed.append(1)
        answer = python.post()
        reads = [query.name for query in python.queried], len(python.world.client.transactions)
        assert not listed and not python.redis.keys() and not python.originals() and not units(python)
        assert not python.outcome() and not python.go.asked and not python.objects.uploads
        return answer.status_code, answer.content, dict(answer.headers), reads

    assert look(SWITCH, OLD_SWITCH) == look()
    assert look()[0] == 409


@pytest.mark.parametrize('switch', [SWITCH, PYTHON_SWITCH])
def test_a_switch_turned_off_while_the_files_were_stored_stops_the_upload(python, switch):
    python.once_stored(lambda: python.switches.remove(switch))
    kept_by_the_phone(python, 'changed')


def upload(case, monkeypatch, **changes):
    """Python's intake as every other caller uses it, on the same account."""
    path = f'syncing/{UID}/audio_omi_pcm16_16000_1_fs160_{case.start}.bin'
    arguments = dict(
        uid=UID,
        job_id='another',
        content_id='another',
        paths=[path],
        lane='fresh',
        recording_age_seconds=7200.0,
        source='omi',
        should_lock=False,
        conversation_id=None,
        client_device_id=PHONE,
        client_platform='ios',
        policy=router.resolve_batch_policy(UID),
    )
    return intake.accept_upload(**{**arguments, **changes})


def cut(maximum):
    yield late_rollover.audio_unit(1.8e9, bytes(32000))


@pytest.mark.parametrize('switch', ['true', 'false'])
@pytest.mark.parametrize('case', ['cut sound', 'earlier content', 'admission store'])
async def test_everything_else_the_closed_intake_refuses_stays_refused(python, monkeypatch, case, switch):
    """With the exception on for this very account. The other half shows that only the closed intake refuses it."""
    monkeypatch.setenv(CLOSED, switch)
    assert late_rollover_python.enabled(UID)
    changes = {
        'cut sound': dict(decode=cut),
        'earlier content': dict(decode=cut, own_run=late_rollover_python.own_run('a' * 64)),
        'admission store': dict(decode=cut, admission_store=python.world.store),
    }[case]
    if case == 'earlier content':
        ledger = python.world.store.run(lambda tx: tx._ref('content', f'{UID}/another').path)
        python.rows[ledger] = dict(status='retryable', job_id='legacy')
    response = await upload(python, monkeypatch, **changes)
    code = json.loads(response.body).get('code')
    if switch == 'true':
        assert (response.status_code, code) == (503, 'sync_batch_unavailable')
        assert response.headers['retry-after'] == '30'
    else:
        assert response.status_code == 202, code
    assert bool([p for p in python.rows if p[0] == NS + '_intakes' and p[1] == 'bp_another']) is (switch == 'false')


def test_the_same_upload_twice_gives_one_set_of_words(python):
    assert python.send() == 'python_sent'
    first, counted_today, kept = python.response.json(), day(python), deepcopy(python.originals())
    assert python.send() == 'python_repeated'
    assert python.response.status_code == 202 and python.response.json()['job_id'] == first['job_id']
    hear(python)
    assert python.send() == 'python_repeated'
    # Nothing is transcribed, stored or counted against the person again.
    assert len(units(python)) == 1 and day(python) == counted_today and python.originals() == kept


@pytest.mark.parametrize(
    'change, outcome',
    [
        (lambda case, made: case.bucket.rows.clear(), 'not_stored'),
        (lambda case, made: deleted(case, made, started_at=at(case.start)), 'deleted'),
    ],
)
@pytest.mark.parametrize('engine', ['python', 'to_go'])
def test_a_repeat_is_accepted_only_while_its_originals_are_kept(python, change, outcome, engine):
    """The phone deletes its copy on that answer. Nothing is sent again either way, nor after a move to Go."""
    python.send()
    (made,) = hear(python)
    moved(python, engine, 1)
    python.claims.clear()
    change(python, made)
    kept_by_the_phone(python, outcome)


def test_a_deletion_after_python_took_the_speech_leaves_the_originals(python):
    """The answer is lost. The next one is a success, so the files must still be there."""
    ordinary = python.world.accept

    async def lost(**kwargs):
        response = await ordinary(**kwargs)
        if not kwargs.get('own_run'):
            return response
        deleted(python, started_at=at(python.start - 60))
        raise ConnectionError

    python.world.accept = lost
    refused(python, 'failed')
    python.world.accept = ordinary
    python.claims.clear()
    assert python.send() == 'python_repeated' and len(units(python)) == 1
    stored(python)


def test_a_conversation_that_only_stands_near_is_never_linked(python):
    python.rows[OWNER] = dict(batch_engine='python', batch_engine_epoch=4)
    made_by_go(python, 60, 90)
    assert python.send() == 'python_sent'
    assert linked(python) == {CID, *hear(python)}


def test_an_upload_that_python_gave_up_on_is_kept_by_the_phone(python):
    """The server lost its copy before anyone listened. A 202 would mark the file as uploaded."""
    assert python.send() == 'python_sent'
    python.rows[(NS + '_jobs', units(python)[0]['id'])].update(state='dead', dead_letter_reason='input_expiring')
    kept_by_the_phone(python, 'python_failed')


@pytest.mark.parametrize('limit', ['account_busy', 'process_busy', 'slow'])
def test_the_limits_of_late_uploads_hold_on_python_too(python, limit):
    taken = 0
    if limit == 'account_busy':
        assert sync_record_wait_cache.claim_late_rollover_account(UID)  # another request
    elif limit == 'process_busy':
        taken = sum(late_rollover._slots.acquire(blocking=False) for _ in range(2))
    else:
        python.on_claim = lambda: python.clock.skip(late_rollover.WORK_SECONDS)
    try:
        assert python.post().status_code == 409 and python.outcome() == [limit]
    finally:
        late_rollover._slots.release(taken) if taken else None
    assert not units(python) and not day(python) and not python.originals()


def test_the_same_audio_in_another_bundle_is_not_sent_again(python):
    parts = [(0, voice(12, seed=3)), (12, voice(12, seed=4))]
    python.place(7200, expired=True)
    python.rows[TARGET].update(started_at=at(python.start - 600), finished_at=at(python.start - 60))
    assert python.send(*parts) == 'python_sent'
    python.claims.clear()
    kept_by_the_phone(python, 'unfinished', parts[1])  # its words may still come
    (made,) = hear(python)
    python.claims.clear()
    kept_by_the_phone(
        python, 'no_words', parts[1]
    )  # Python has listened, but the conversation has words of four seconds only
    python.claims.clear()
    say(python, (0, 24), key=made)
    python.rows[(*ROWS, made)]['finished_at'] = at(python.start + 24)
    assert python.send(parts[1]) == 'python_covered'
    assert python.seconds == {'covered': 12.0} and len(units(python)) == 1
    assert linked(python) == {CID, made}


@pytest.mark.parametrize('state', ['ready', 'leased', 'retry', 'result_ready', 'allowance_held', 'dead'])
def test_audio_that_python_still_holds_is_not_sent_again(python, state):
    python.send()
    python.claims.clear()
    python.rows[(NS + '_jobs', units(python)[0]['id'])]['state'] = state
    kept_by_the_phone(python, 'unfinished', (6, voice(20, seed=5)))


def after_go(python):
    """The account was on Go when it sent the file, and is back on Python with the next epoch."""
    moved(python, 'to_go', 3)
    parts = [(0, voice(12, seed=3)), (12, voice(12, seed=4))]
    assert python.send(*parts) == 'sent'
    moved(python, 'python', 4)
    python.claims.clear()
    return parts


def handed_back(python, **status):
    """What the hand-back writes for every receipt of the epoch. ``status`` is what Go says about it now."""
    ((late_id, receipt),) = python.go.receipts.items()
    ledger = python.world.store.run(lambda tx: tx._ref('content', f'{UID}/{late_id}').path)
    python.rows[ledger] = dict(
        engine='go', status='go_session_receipt', job_id=receipt['job_id'], dispatch_protocol='x'
    )
    python.go.statuses[receipt['job_id']] = {**receipt, **status}
    return receipt['job_id']


def test_a_file_go_took_before_is_answered_by_the_receipt_that_came_back_with_the_account(python):
    parts = after_go(python)
    job = handed_back(python, status='completed')
    assert python.send(*parts) == 'python_repeated'
    assert python.response.json()['job_id'] == job
    assert not units(python) and not day(python) and len(python.go.sent) == 1


def test_a_row_of_gos_from_an_earlier_epoch_is_not_taken_for_pythons(python):
    parts = after_go(python)
    handed_back(python, status='completed')
    python.go.receipts.clear()
    moved(python, 'to_go', 5)
    refused(python, 'go_unfinished', *parts)  # as without that row: what Go heard decides


@pytest.mark.parametrize('switch', ['true', 'false'])
def test_a_file_go_took_but_never_heard_is_not_taken_whole(python, monkeypatch, switch):
    """The ordinary intake calls it a new attempt, and would send everything in it, holes and all."""
    parts = after_go(python)
    handed_back(python, status='failed', reason_code=go_session_intake.ALLOWANCE_EXPIRED)
    monkeypatch.setenv(CLOSED, switch)
    refused(python, 'admission_refused', *parts)
    assert not units(python) and not day(python)


def test_a_repeat_does_not_finish_the_accounts_way_back_either(python):
    """It is answered for the engine the route read, though an operator has parked the account since."""
    parts = after_go(python)
    handed_back(python, status='failed', reason_code=go_session_intake.ALLOWANCE_EXPIRED)
    before = handbacks()
    # The first query comes after the route has read the owner: whether a deletion took the originals.
    python.world.client.on_query = lambda query: moved(python, 'to_python', 5)
    refused(python, 'admission_refused', *parts)
    assert python.rows[OWNER]['batch_engine'] == 'to_python' and handbacks() == before


def test_a_conversation_of_gos_that_is_deleted_already_gets_no_link(python):
    """Else a repeat would take the original for a deleted one, and erase what an accepted upload stored."""
    moved(python, 'python', 4)
    say(python, (0, 4))
    gone = deleted_session(python, 29)
    assert python.send() == 'python_sent'
    assert 'bss_' + 'a' * 64 in linked(python) and gone not in linked(python)
    python.claims.clear()
    assert python.send() == 'python_repeated'
    stored(python)


@pytest.mark.parametrize(
    'state, words, outcome',
    [
        ('working', False, 'go_unfinished'),
        ('failed', False, 'go_unfinished'),
        ('text', False, 'no_words'),
        ('text', True, 'python_covered'),
    ],
)
def test_without_the_receipt_what_go_heard_decides(python, state, words, outcome):
    parts = after_go(python)
    python.go.hear(state)
    (piece,) = python.go.pieces
    if words:
        say(python, (0, 24), key=piece['conversation'])
    python.go.sent.clear()
    if outcome.startswith('python'):
        assert python.send(parts[1]) == outcome
    else:
        kept_by_the_phone(python, outcome, parts[1])
    assert not units(python)


def test_when_go_cannot_be_asked_the_phone_keeps_the_file(python):
    python.rows[OWNER] = dict(batch_engine='python', batch_engine_epoch=4)
    python.go.down = True
    kept_by_the_phone(python, 'go_unavailable')


def test_an_account_that_was_never_on_go_does_not_ask_it(python):
    python.go.down = True
    assert python.send() == 'python_sent' and not python.go.asked


@pytest.mark.parametrize('state', ['waiting for the GPU', 'transcribed', 'in a conversation'])
def test_after_the_move_to_go_the_words_python_makes_are_not_made_again(python, state):
    python.send()
    job = python.response.json()['job_id']
    if state == 'in a conversation':
        hear(python)
    elif state == 'transcribed':
        transcribed(python, units(python)[0]['id'])

    moved(python, 'to_go', 1)
    python.claims.clear()
    refused(python, 'other_conversation', (6, voice(20, seed=5)))
    python.claims.clear()
    assert python.send() == 'python_repeated' and python.response.json()['job_id'] == job
    assert len(units(python)) == 1 and not python.go.sent
    stored(python)
    python.claims.clear()
    assert python.send((40, voice(20, seed=6))) == 'sent'  # Python has nothing of this


async def test_a_repair_of_an_earlier_python_job_stays_refused(python, monkeypatch):
    ledger = python.world.store.run(lambda tx: tx._ref('content', f'{UID}/another').path)
    python.rows[ledger] = dict(dispatch_protocol='batch_v1', job_id='bp_first', artifact_missing_units=['unit'])
    response = await upload(python, monkeypatch, repair_job_id='bp_first')
    assert response.status_code == 503 and json.loads(response.body)['code'] == 'sync_batch_unavailable'


@pytest.mark.parametrize(
    'answer, outcome',
    [
        (lambda: intake.sync_unavailable_response('python_intake_refused'), 'admission_refused'),
        (lambda: None, 'admission_refused'),
        (lambda: 1 / 0, 'failed'),
    ],
    ids=['a 503', 'nothing', 'an error'],
)
def test_whatever_python_answers_the_phone_gets_todays_refusal(python, answer, outcome):
    """The person's day is given back, and the next try is accepted."""
    ordinary = python.world.accept

    async def instead(**kwargs):
        if not kwargs.get('own_run'):
            return await ordinary(**kwargs)  # how the route learns whose recording it is
        assert day(python) == 24.0  # held while the upload is admitted
        return answer()

    python.world.accept = instead
    kept_by_the_phone(python, outcome)
    python.world.accept = ordinary
    python.claims.clear()
    assert python.send() == 'python_sent' and day(python) == 24.0


def test_a_day_has_a_limit_of_speech(python):
    assert late_rollover_python.DAY_LIMIT_SECONDS == 2 * 3600
    sync_record_wait_cache.take_late_speech(UID, late_rollover_python.DAY_LIMIT_SECONDS - 23)
    kept_by_the_phone(python, 'python_limit')
    sync_record_wait_cache.take_late_speech(UID, -1)
    python.claims.clear()
    assert python.send() == 'python_sent' and day(python) == late_rollover_python.DAY_LIMIT_SECONDS


def test_without_the_counter_nothing_is_sent(python):
    def gone():
        if python.claims:  # the files are claimed, so this is the count of the day
            raise ConnectionError

    python.on_claim = gone
    kept_by_the_phone(python, 'failed')
    python.claims.clear()
    say(python, (0, 30))  # nothing is missing, so nothing has to be counted
    assert python.send() == 'python_covered'


@pytest.mark.parametrize(
    'minutes, left, earlier, outcome',
    [
        (False, None, 0, 'python_no_minutes'),
        (True, SPARE + 23, 0, 'python_no_minutes'),  # live listening may use some up before the GPU gets to it
        (True, SPARE + 24, 0, 'python_sent'),
        (True, SPARE + 30, 10, 'python_no_minutes'),  # what was sent earlier today may not be billed yet
        (True, None, 10, 'python_sent'),
    ],
)
def test_speech_the_person_has_no_minutes_for_stays_on_the_phone(python, minutes, left, earlier, outcome):
    """A unit without minutes would wait on the server for good: the closed intake never releases it."""
    python.minutes, python.left = minutes, left
    sync_record_wait_cache.take_late_speech(UID, earlier)
    if outcome == 'python_sent':
        assert python.send() == outcome
    else:
        kept_by_the_phone(python, outcome)


@pytest.mark.parametrize('v3', [True, False])
@pytest.mark.parametrize(
    'age, outcome',
    [(20 * HOUR, 'loud'), (30 * HOUR, None), (71 * HOUR, None), (73 * HOUR, 'quiet'), (30 * DAY, 'quiet')],
)
def test_late_speech_is_announced_only_while_it_is_new(python, monkeypatch, v3, age, outcome):
    """Between one day and three it would be announced as new, so the phone waits. After that no card is needed."""
    if not v3:
        monkeypatch.delenv(V3)
    python.place(age)
    if outcome is None:
        kept_by_the_phone(python, 'wait_for_quiet')
        return
    assert python.send() == 'python_sent'
    (made,) = hear(python, clock=python.start + age)
    row = python.rows[(*ROWS, made)]
    assert historical_tier.is_historical(row) is (outcome == 'quiet')
    assert bool(python.webhooks.called) is (outcome == 'loud')


@pytest.mark.parametrize('hours, outcome', [(27.5, None), (31.5, None), (34.5, None), (23.9, 'python_sent')])
def test_older_speech_is_not_announced_because_newer_speech_came_with_it(python, hours, outcome):
    """Between one and three days old it waits, whatever else is in the upload."""
    python.place(hours * HOUR)
    newer = (hours - 23.5) * HOUR
    parts = [(0, voice(12, seed=3)), (newer, voice(12, seed=4))]
    if outcome:
        assert python.send(*parts) == outcome
    else:
        kept_by_the_phone(python, 'wait_for_quiet', *parts)


@pytest.mark.parametrize('hours', [-13, 13])
def test_files_from_another_time_than_their_conversation_are_refused(python, hours):
    begin = python.start + hours * HOUR
    python.rows[TARGET].update(started_at=at(begin), finished_at=at(begin + 60))
    kept_by_the_phone(python, 'not_this_recording')
    assert not python.originals()


@pytest.mark.parametrize('change', PUT_AWAY)
def test_a_card_the_person_put_away_keeps_its_speech_away(python, change):
    beside(python, 'card', v3_derived=True, record_lane_owner=None, **change)
    kept_by_the_phone(python, 'restricted')
    assert not python.originals()


def test_a_legal_hold_stops_deletion_and_never_an_upload(python):
    python.rows[('legal_holds', UID)] = {'status': 'active'}
    assert python.send() == 'python_sent' and hear(python)


@pytest.mark.parametrize(
    'change, outcome',
    [
        (lambda case: deleted(case, started_at=at(case.start)), 'deleted'),
        (lambda case: say(case, (0, 30)), 'changed'),
        (lambda case: unit(case, state='ready'), 'unfinished'),
        (lambda case: case.rows.update({OWNER: dict(batch_engine='to_go', batch_engine_epoch=1)}), 'changed'),
    ],
)
def test_everything_is_checked_again_right_before_sending(python, change, outcome):
    python.once_stored(lambda: change(python))
    kept_by_the_phone(python, outcome)


def test_a_deletion_while_the_files_are_stored_leaves_no_new_copy(python):
    python.once_stored(lambda: deleted(python, started_at=at(python.start)))
    kept_by_the_phone(python, 'deleted')
    assert not python.originals()


def test_the_working_copies_of_a_refused_upload_are_left_to_the_sweep(python):
    """Python stores each piece of speech before the last check. The sweep takes what no job names after two hours."""
    python.once_stored(lambda: deleted(python, started_at=at(python.start)))
    kept_by_the_phone(python, 'deleted')
    (name,) = python.objects.objects
    ((key, copy),) = [(path[1], row) for path, row in python.rows.items() if path[0] == NS + '_artifacts']
    assert copy['uri'].split('#')[0].endswith(name) and 'cleanup_after' not in copy
    done = copy['write_pending_until'] + batch_pipeline_staging.ORPHAN_GRACE
    assert done < datetime.now(timezone.utc) + timedelta(hours=3)
    for now, due in ((done - timedelta(seconds=1), None), (done, done)):
        batch_pipeline_staging.reap_one(python.world.store, key, now)
        assert python.rows[(NS + '_artifacts', key)].get('cleanup_after') == due


@pytest.mark.parametrize('how', LEFT_BEHIND)
@pytest.mark.parametrize('said', [(0, 30), (0, 4)], ids=['nothing to send', 'speech to send'])
def test_what_a_try_left_of_a_deleted_conversation_goes_with_the_next_one(python, how, said):
    beside(python, 'near', begin=20, end=60)
    say(python, said)

    def goes():
        del python.rows[(*ROWS, 'near')]
        deleted(python, 'near', started_at=at(python.start + 20))

    assert left_behind(python, how, goes) == 1 and 'near' in linked(python)
    kept_by_the_phone(python, 'deleted')
    assert not python.originals()


def test_what_a_try_left_of_the_named_conversation_goes_too(python):
    def goes():
        python.rows[TARGET]['deleted'] = True
        deleted(python, CID, started_at=at(python.start + 200))  # too late after the file to be found by its time

    assert left_behind(python, LEFT_BEHIND[0], goes) == 1
    answer = python.post()
    assert answer.status_code == 409 and answer.json()['code'].endswith('_privacy_blocked')
    assert not python.originals() and not units(python)


def test_deleting_the_recording_stops_its_speech_and_nothing_waits_behind_it(python):
    """The person deletes it after the GPU has listened, right before the projector makes the conversation."""
    assert python.send((0, voice(12, seed=3)), (30, voice(12, seed=4))) == 'python_sent'
    on_their_way = [row['id'] for row in units(python)]
    for unit_id in on_their_way:
        transcribed(python, unit_id)
    python.rows[TARGET]['deleted'] = True
    deleted(python, CID, started_at=at(python.start))
    kept = {path: deepcopy(row) for path, row in python.rows.items() if path[:-1] == ROWS}
    for unit_id in on_their_way:
        receipt = project(python, unit_id)
        assert receipt['privacy_reason'] == 'conversation_deleted' and not receipt.get('created')
        assert python.rows[OWNER]['projection_watermark'] == unit_id
    assert {path: row for path, row in python.rows.items() if path[:-1] == ROWS} == kept


def test_a_phone_that_can_ask_for_coverage_is_served_too(python, client):  # noqa: F811
    client.headers['X-Omi-Wal-Coverage'] = '1'
    assert python.send() == 'python_sent'


def test_a_hole_between_two_files_is_not_sent_as_silence(python):
    assert python.send((0, voice(12, seed=3)), (30, voice(12, seed=4))) == 'python_sent'
    assert sent(python) == [(6, 6), (30, 12)]
    assert python.seconds == {'covered': 4.0, 'edge': 2.0, 'python_sent': 18.0}
    first, second = (row['id'] for row in units(python))
    made = hear(python)
    assert made <= linked(python)
    python.claims.clear()
    # What the phone finds between them later is new, up to the two seconds in which a line may begin late.
    assert python.send((12, voice(18, seed=5))) == 'python_sent'
    assert python.seconds == {'edge': 2.0, 'python_sent': 16.0}
    assert [span for row, span in zip(units(python), sent(python)) if row['id'] not in (first, second)] == [(12, 16)]


def test_long_speech_is_sent_in_units_every_language_can_take_and_stays_together(python, monkeypatch):
    assert late_rollover_python.UNIT_SECONDS <= intake.SAMPLE_SCAN_SECONDS
    monkeypatch.setattr(late_rollover_python, 'UNIT_SECONDS', 10)
    assert python.send() == 'python_sent'
    assert sent(python) == [(6, 10), (16, 10), (26, 4)]
    made = hear(python)
    assert len(made) == 1 and made <= linked(python)


@pytest.mark.parametrize('old_on', [True, False])
def test_older_audio_needs_the_switch_for_old_files_too(python, old_on):
    if not old_on:
        python.switches.remove(OLD_SWITCH)
    python.place(50 * DAY, expired=True)
    if old_on:
        assert python.send() == 'python_sent' and sent(python) == [(6, 24)]
        assert hear(python, clock=python.start + 50 * DAY)
    else:
        kept_by_the_phone(python, 'no_units')


@pytest.mark.parametrize(
    'change, outcome',
    [
        (lambda case: live_piece(case, 12, 20), 'live_sound'),
        (lambda case: case.rows[TARGET].update(record_audio_closed=False), 'unfinished'),
        (lambda case: case.rows[UNIT].update(recovery_state='held'), 'unfinished'),
        (lambda case: say(case, (0, 30, 'only three words')), 'long_line'),
        (lambda case: case.rows[UNIT].update(duration_seconds=30.0), 'no_words'),
        (lambda case: case.rows[TARGET].update(has_transcript_corrections=True), 'edited'),
        (lambda case: beside(case, client_device_id='ios_87654321') and say(case, (10, 14), key='other'), None),
    ],
)
def test_every_doubt_keeps_the_refusal(python, change, outcome):
    change(python)
    kept_by_the_phone(python, outcome or 'other_conversation')


def test_a_worker_that_does_not_know_the_mark_stops_at_this_upload(python, monkeypatch):
    """Neither joined nor lost: the person's queue waits there until a worker that knows the mark runs."""
    python.send()
    (row,) = units(python)
    transcribed(python, row['id'])
    known = [(field.name, field.type, field) for field in fields(ProjectionBinding) if field.name != 'own_run']
    before = {path: deepcopy(row) for path, row in python.rows.items() if path[:-1] == ROWS}
    with monkeypatch.context() as older:
        older.setattr(protocol, 'ProjectionBinding', make_dataclass('ProjectionBinding', known, frozen=True))
        with pytest.raises(TypeError, match='own_run'):
            project(python, row['id'])
    assert {path: row for path, row in python.rows.items() if path[:-1] == ROWS} == before
    result = python.rows[(NS + '_results', row['id'])]
    assert result['projection_state'] == 'pending' and not result.get('projection')
    assert project(python, row['id'])['created']


def test_a_file_the_route_stored_first_is_linked_to_the_new_conversation(python):
    assert python.send(name='audio_omimobilebatch_pcm16_16000_1_fs160') == 'python_sent'
    assert linked(python) == {CID, *hear(python)}


def test_the_day_is_counted_in_redis_and_ends(python):
    key, today = sync_record_wait_cache.take_late_speech(UID, 24.0)
    assert today == 24.0 and UID not in key
    assert sync_record_wait_cache.take_late_speech(UID, 6.0) == (key, 30.0)
    assert DAY < python.redis.ttl(key) <= 2 * DAY
    sync_record_wait_cache.give_back_late_speech(key, 24.0)
    assert day(python) == 6.0 and DAY < python.redis.ttl(key) <= 2 * DAY
    python.redis_server.connected = False
    sync_record_wait_cache.give_back_late_speech(key, 6.0)  # the refusal still reaches the phone
    with pytest.raises(redis.ConnectionError):
        sync_record_wait_cache.take_late_speech(UID, 24.0)
    python.redis_server.connected = True
    assert day(python) == 6.0


@pytest.fixture
def queue(python, monkeypatch, capsys):
    """What the operator's check prints and returns."""
    monkeypatch.setattr(late_rollover_python_queue.firestore, 'Client', lambda **kwargs: python.world.client)

    def look():
        status = late_rollover_python_queue.main(['--project', 'synthetic', '--stage', 'dev'])
        return status, capsys.readouterr().out.strip()

    return look


def test_the_queue_is_empty_only_when_every_upload_reached_its_conversation(python, queue):
    """What has to be true before Python batch processing may be turned off."""
    assert queue() == (0, 'late_rollover_python waiting=0 taken=0')
    python.send()
    ledger = python.world.store.run(
        lambda tx: tx._ref('content', f"{UID}/{units(python)[0]['projection_binding']['content_id']}").path
    )
    for step in ('admitted', 'in a conversation, not finished'):
        assert queue() == (1, 'late_rollover_python waiting=1 taken=1'), step
        hear(python)
    python.rows[ledger]['status'] = 'partial'  # text that is held back
    assert queue()[0] == 1
    python.rows[ledger]['status'] = 'completed'
    assert queue() == (0, 'late_rollover_python waiting=0 taken=1')
    python.rows[ledger]['status'] = 'processing'
    python.rows[(NS + '_jobs', units(python)[0]['id'])]['state'] = 'privacy_blocked'  # the person deleted it
    assert queue() == (0, 'late_rollover_python waiting=0 taken=1')


async def test_no_other_upload_is_counted_as_one_of_these(python, monkeypatch, queue):
    monkeypatch.setenv(CLOSED, 'false')
    assert (await upload(python, monkeypatch, decode=cut)).status_code == 202
    assert queue() == (0, 'late_rollover_python waiting=0 taken=0')
