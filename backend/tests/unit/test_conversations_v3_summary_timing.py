"""Where one conversation's summary pass spends its time (utils/conversations/v3/summary_timing.py), and the
other measurements added with it: End to title, how a summary wait ended, the early show's outcome.

Measurement only: these assert what is observed, that a faulty meter never reaches the pass, and that
the series survive the sync services' scrape allow-lists.
"""

import asyncio
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from utils.conversations.v3 import metrics, summary_timing, summary_wake

BACKEND = Path(__file__).resolve().parents[2]
AT = datetime(2026, 12, 2, 12, tzinfo=timezone.utc)


def _count(end, step):
    for metric in metrics.SUMMARY_STEP_SECONDS.collect():
        for sample in metric.samples:
            if sample.name.endswith('_count') and sample.labels == {'end': end, 'step': step}:
                return sample.value
    return 0


def _sum(end, step):
    for metric in metrics.SUMMARY_STEP_SECONDS.collect():
        for sample in metric.samples:
            if sample.name.endswith('_sum') and sample.labels == {'end': end, 'step': step}:
                return sample.value
    return 0


def test_a_pass_observes_each_step_it_reached_and_the_three_sums(monkeypatch):
    clock = iter([0.0, 0.5, 2.5, 8.5, 9.0, 9.5, 30.0, 30.0])
    monkeypatch.setattr(summary_timing.time, 'monotonic', lambda: next(clock))
    before = {step: _count('manual', step) for step in (*summary_timing.STEPS, 'total', 'to_text', 'after_text')}
    sums = {step: _sum('manual', step) for step in ('speaker_evidence', 'notes', 'to_text', 'after_text', 'total')}

    @summary_timing.measured
    def run(uid):
        summary_timing.user_ended(True)
        summary_timing.mark('begin')  # 0.5
        summary_timing.mark('speaker_evidence')  # 2.0
        summary_timing.mark('notes')  # 6.0
        summary_timing.mark('persist')  # 0.5: the text is stored at 9.0
        summary_timing.mark('shown')  # 0.5
        summary_timing.mark('settle')  # 20.5
        return 'value'

    assert run('u') == 'value'
    for step in ('begin', 'speaker_evidence', 'notes', 'persist', 'shown', 'settle', 'total', 'to_text', 'after_text'):
        assert _count('manual', step) == before[step] + 1, step
    for step in ('tail', 'context', 'speaker_final_pass', 'people', 'folder', 'apps', 'effects'):
        assert _count('manual', step) == before[step], step
    assert _sum('manual', 'speaker_evidence') == pytest.approx(sums['speaker_evidence'] + 2.0)
    assert _sum('manual', 'notes') == pytest.approx(sums['notes'] + 6.0)
    assert _sum('manual', 'to_text') == pytest.approx(sums['to_text'] + 9.0)
    assert _sum('manual', 'after_text') == pytest.approx(sums['after_text'] + 21.0)
    assert _sum('manual', 'total') == pytest.approx(sums['total'] + 30.0)


def test_a_pass_that_stored_no_text_has_no_text_sums_and_an_unlabelled_pass_is_automatic():
    before = {step: _count('auto', step) for step in ('begin', 'total', 'to_text', 'after_text')}

    @summary_timing.measured
    def run(uid):
        summary_timing.mark('begin')

    run('u')
    assert _count('auto', 'begin') == before['begin'] + 1
    assert _count('auto', 'total') == before['total'] + 1
    assert _count('auto', 'to_text') == before['to_text']
    assert _count('auto', 'after_text') == before['after_text']


def test_a_raising_pass_is_still_observed_and_the_error_passes_through():
    before = _count('auto', 'total')

    @summary_timing.measured
    def run(uid):
        raise RuntimeError('pass failed')

    with pytest.raises(RuntimeError, match='pass failed'):
        run('u')
    assert _count('auto', 'total') == before + 1


def test_a_faulty_meter_never_reaches_the_pass(monkeypatch):
    monkeypatch.setattr(summary_timing, '_finish', lambda *a: (_ for _ in ()).throw(ValueError('meter')))

    @summary_timing.measured
    def run(uid):
        summary_timing.mark('begin')
        return 'value'

    assert run('u') == 'value'
    summary_timing.mark('begin')  # outside a pass: nothing happens
    summary_timing.user_ended(True)


def test_a_slow_pass_writes_one_line_with_the_account_only_as_its_tag(monkeypatch, caplog):
    clock = iter([0.0, 12.0, 12.5, 12.5])
    monkeypatch.setattr(summary_timing.time, 'monotonic', lambda: next(clock))

    @summary_timing.measured
    def run(uid):
        summary_timing.mark('speaker_evidence')
        summary_timing.mark('persist')

    with caplog.at_level('INFO', logger=summary_timing.logger.name):
        run('private-account-id')
    lines = [record.getMessage() for record in caplog.records if 'v3_summary_timing' in record.getMessage()]
    assert len(lines) == 1
    assert 'speaker_evidence_ms=12000' in lines[0] and 'persist_ms=500' in lines[0] and 'to_text_ms=12500' in lines[0]
    assert 'private-account-id' not in lines[0] and metrics.owner_tag('private-account-id') in lines[0]


@pytest.mark.slow
def test_the_summary_pass_and_process_conversation_mark_every_step_in_order():
    service = (BACKEND / 'utils/conversations/v3/service.py').read_text()
    process = (BACKEND / 'utils/conversations/process_conversation.py').read_text()
    assert '@summary_timing.measured\ndef _process(' in service
    in_service = re.findall(r"summary_timing\.mark\('(\w+)'\)", service)
    in_process = re.findall(r"v3_summary_timing\.mark\('(\w+)'\)", process)
    final_pass = (BACKEND / 'utils/conversations/final_pass_batch.py').read_text()
    assert in_process == ['context', 'speaker_final_pass', 'people', 'notes', 'persist', 'folder', 'apps', 'effects']
    assert sorted(in_service) == sorted(['begin', 'tail', 'shown', 'settle'])
    # The speaker step is split where its whole-conversation pass begins.
    assert "summary_timing.mark('speaker_evidence')\n    if not final_pass_enabled_for(" in final_pass
    assert set(in_service) | set(in_process) | {'speaker_evidence', 'tail_work'} == set(summary_timing.STEPS)


@pytest.mark.parametrize('profile', ['cloud_run_gmp_sync.yaml', 'cloud_run_gmp_backend_sync.yaml'])
@pytest.mark.slow
def test_the_new_series_survive_the_sync_scrape_allow_lists(profile):
    config = yaml.safe_load((BACKEND / 'deploy' / profile).read_text())
    rules = [rule['regex'] for rule in config['spec']['endpoints'][0]['metricRelabeling'] if rule['action'] == 'keep']
    histograms = (
        'omi_conversations_v3_summary_step_seconds',
        'omi_conversations_v3_end_to_title_seconds',
        'omi_conversations_v3_summary_wait_seconds',
        'omi_conversations_v3_summary_follow_sections',
    )
    counters = (
        'omi_conversations_v3_summary_early_show_total',
        'omi_conversations_v3_summary_feed_passes_total',
        'omi_conversations_v3_summary_feed_sections_total',
        'omi_conversations_v3_summary_follows_total',
        'omi_conversations_v3_task_busy_total',
        'omi_conversations_v3_ended_back_to_transcribing_total',
    )
    names = [f'{name}_{suffix}' for name in histograms for suffix in ('bucket', 'count', 'sum')] + list(counters)
    for name in names:
        assert any(re.fullmatch(rule, name) for rule in rules), name


def _titles(path):
    for metric in metrics.END_TO_TITLE.collect():
        for sample in metric.samples:
            if sample.name.endswith('_count') and sample.labels == {'path': path}:
                return sample.value
    return 0


def test_end_to_title_is_observed_once_for_a_conversation_its_user_ended():
    ended = {'v3_derived': True, 'manual_end': True, 'v3_manual_cut_at': AT, 'finished_at': AT - timedelta(minutes=1)}
    titled = {**ended, 'structured': {'title': 'A title'}}
    before = _titles('outline')
    metrics.observe_end_to_title(titled, None, 'outline', now=AT + timedelta(seconds=3))
    metrics.observe_end_to_title(titled, {**ended, 'structured': {}}, 'outline', now=AT + timedelta(seconds=3))
    assert _titles('outline') == before + 2
    # Already titled, untitled, or not ended by its user: nothing.
    metrics.observe_end_to_title(titled, titled, 'outline', now=AT + timedelta(seconds=9))
    metrics.observe_end_to_title({**ended, 'structured': {}}, None, 'outline')
    metrics.observe_end_to_title({**titled, 'manual_end': False}, None, 'outline')
    assert _titles('outline') == before + 2


def test_an_ended_conversation_put_back_to_transcribing_is_counted_by_what_it_showed():
    def count(was):
        return metrics.ENDED_BACK_TO_TRANSCRIBING.labels(was)._value.get()

    before = {was: count(was) for was in ('writing', 'done')}
    metrics.observe_back_to_transcribing({'tile_state': 'done'})
    metrics.observe_back_to_transcribing({'tile_state': 'writing'})
    # A row that was not yet shown as writing or done (new, live or already transcribing) is not a step back.
    for prior in (None, {}, {'tile_state': 'live'}, {'tile_state': 'transcribing'}):
        metrics.observe_back_to_transcribing(prior)
    assert {was: count(was) for was in ('writing', 'done')} == {was: before[was] + 1 for was in before}
    service = (BACKEND / 'utils/conversations/v3/service.py').read_text()
    assert 'metrics.observe_back_to_transcribing(prior)' in service


@pytest.mark.slow
def test_the_builder_observes_the_title_at_its_commit_and_the_summary_pass_at_its_write():
    service = (BACKEND / 'utils/conversations/v3/service.py').read_text()
    assert "metrics.observe_end_to_title(planned_row, existing.get(planned_row['id']), 'outline')" in service
    assert "metrics.observe_end_to_title(titled, row, 'summary')" in service


def _waits(until, result, by):
    for metric in metrics.SUMMARY_WAIT_SECONDS.collect():
        for sample in metric.samples:
            if sample.name.endswith('_count') and sample.labels == {'until': until, 'result': result, 'by': by}:
                return sample.value
    return 0


class _Subscription:
    def __init__(self):
        self.messages = asyncio.Queue()

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None

    async def subscribe(self, channel):
        self.messages.put_nowait({'type': 'subscribe'})

    async def get_message(self, ignore_subscribe_messages=False, timeout=None):
        try:
            return await asyncio.wait_for(self.messages.get(), timeout)
        except asyncio.TimeoutError:
            return None


@pytest.fixture
def waiter(monkeypatch):
    from database import redis_db

    monkeypatch.setenv('OMI_ENV_STAGE', 'local')
    subscription = _Subscription()

    async def get_redis():
        return SimpleNamespace(pubsub=lambda: subscription)

    monkeypatch.setattr(redis_db, 'get_async_redis_client', get_redis)
    state = {'row': {'id': 'c', 'v3_derived': True, 'tile_state': 'writing'}}

    async def read():
        return dict(state['row'])

    async def connected():
        return False

    return SimpleNamespace(sub=subscription, state=state, read=read, connected=connected)


DONE = {'id': 'c', 'v3_derived': True, 'tile_state': 'done'}


@pytest.mark.asyncio
async def test_a_wait_answered_by_its_first_read_says_so(waiter):
    before = _waits('summary', 'ready', 'first_read')
    waiter.state['row'] = DONE
    await summary_wake.wait('u', 'c', waiter.read, waiter.connected)
    assert _waits('summary', 'ready', 'first_read') == before + 1


@pytest.mark.asyncio
@pytest.mark.slow
async def test_a_wait_ended_by_a_wake_says_so(waiter):
    before = _waits('summary', 'ready', 'wake')

    async def wake():
        await asyncio.sleep(0.02)
        waiter.state['row'] = DONE
        waiter.sub.messages.put_nowait({'type': 'message', 'data': 'c'})

    waking = asyncio.create_task(wake())
    await summary_wake.wait('u', 'c', waiter.read, waiter.connected, seconds=5)
    await waking
    assert _waits('summary', 'ready', 'wake') == before + 1


@pytest.mark.asyncio
@pytest.mark.slow
async def test_a_wait_ended_by_its_timed_reread_says_so(waiter):
    before = _waits('summary', 'ready', 'recheck')

    async def land():
        await asyncio.sleep(0.02)
        waiter.state['row'] = DONE

    landing = asyncio.create_task(land())
    await summary_wake.wait('u', 'c', waiter.read, waiter.connected, seconds=0.12, recheck=0.05)
    await landing
    assert _waits('summary', 'ready', 'recheck') == before + 1


@pytest.mark.asyncio
@pytest.mark.slow
async def test_a_wait_that_ran_out_says_so(waiter):
    before = _waits('summary', 'outline', 'expired')
    await summary_wake.wait('u', 'c', waiter.read, waiter.connected, seconds=0.05)
    assert _waits('summary', 'outline', 'expired') == before + 1
