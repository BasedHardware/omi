"""Paired owner replay through the live Dream coordinator and encrypted run store."""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from unittest.mock import AsyncMock

import httpx
import pytest

from config.policy.batch import cohort_bucket
from database import review_store
from models.agent_tools import Search
from tests.unit.test_dream_harness_runtime import UID, runtime, scripted, store  # pyright: ignore[reportUnusedImport]
from utils import dream_agent, dream_reuse, dream_seed, dream_harness_transport as transport
from utils.dream_harness_transport import MAIN_LANE, VERIFY_LANE
from utils.dream_reuse import MODE, PERCENT, Shadow


def test_unset_settings_sample_every_owner(monkeypatch):
    # Production default: no cohort list and no secret, only the stable bucket.
    monkeypatch.delenv(MODE, raising=False)
    monkeypatch.delenv(PERCENT, raising=False)
    assert isinstance(dream_reuse.start(UID), Shadow)
    assert isinstance(dream_reuse.start('another-owner'), Shadow)


def test_stable_bucket_widens_by_percent_only(monkeypatch):
    monkeypatch.delenv(MODE, raising=False)
    bucket = cohort_bucket(UID, dream_reuse.COHORT, formula='modulo')
    monkeypatch.setenv(PERCENT, str(bucket))
    assert dream_reuse.start(UID) is None
    monkeypatch.setenv(PERCENT, str(bucket + 1))
    assert dream_reuse.start(UID) is not None
    monkeypatch.setenv(PERCENT, '100')
    assert dream_reuse.start(UID) is not None


@pytest.mark.parametrize('raw', ['', '0', '-1', '101', '2.5', 'abc'])
def test_zero_or_malformed_percent_selects_nobody(monkeypatch, raw):
    monkeypatch.delenv(MODE, raising=False)
    monkeypatch.setenv(PERCENT, raw)
    assert dream_reuse.start(UID) is None


def test_off_is_the_kill_and_unknown_values_stay_on(monkeypatch):
    monkeypatch.delenv(PERCENT, raising=False)
    for value in ('off', 'serve'):
        monkeypatch.setenv(MODE, value)
        assert dream_reuse.start(UID) is None
    for value in ('shadow', 'unknown', ''):
        monkeypatch.setenv(MODE, value)
        assert dream_reuse.start(UID) is not None


@pytest.mark.parametrize('mode,percent', [('shadow', '100'), ('off', '100'), ('shadow', '0')])
def test_live_disagreement_wins_and_snapshot_is_private(runtime, monkeypatch, mode, percent):
    monkeypatch.setenv(MODE, mode)
    monkeypatch.setenv(PERCENT, percent)
    load = dream_seed.load
    live = scripted([False, False])
    observed = []

    def seed(uid, caps, *, shadow=None):
        observed.append(shadow)
        return load(uid, caps)

    async def post(url, *, json, **kwargs):
        result = await live(UID, json['model'], None, json['messages'])
        message = result.messages[0] if result.messages else {'content': result.value.model_dump_json()}
        return httpx.Response(
            200,
            json={
                'choices': [{'message': message, 'finish_reason': 'stop'}],
                'usage': {'prompt_tokens': 15, 'completion_tokens': 5},
            },
        )

    monkeypatch.setattr(dream_seed, 'load', seed)
    monkeypatch.setattr(transport.dream_capacity, 'available_model', AsyncMock(return_value=transport.DREAM_MODEL))
    monkeypatch.setattr(transport, 'get_llm_gateway_client', lambda: SimpleNamespace(post=post))
    monkeypatch.setattr(transport, 'get_llm_gateway_base_url', lambda: 'https://synthetic.invalid')
    monkeypatch.setattr(transport, 'llm_gateway_headers', lambda **kwargs: {})
    monkeypatch.setattr(transport, 'get_llm_gateway_semaphore', lambda: asyncio.Semaphore(1))
    report = asyncio.run(dream_agent.run_pass(UID, judge=False))
    assert report['outcomes'][0]['status'] == 'verifier_disagree'
    assert 'reuse_v1' not in report
    raw = runtime.rows['users', UID, 'dream_runs', report['run_id']]
    assert 'reuse_v1' not in raw
    source = review_store.require_doc(UID, raw)['source']
    if mode == 'off' or percent == '0':
        assert observed == [None]
        assert 'reuse_v1' not in source
        return
    snapshot = source['reuse_v1']
    assert set(snapshot) == {'evidence', 'inputs', 'window', 'verification'}
    assert all(len(value) == 64 and int(value, 16) >= 0 for value in snapshot.values())
    assert dream_reuse.supported(source) == set()
    assert len(set(observed[0].verify)) == 2


def replay(owner=UID, *, version: str | None = '1', hit='one', complete=True, window='today', votes=(True, True)):
    shadow = Shadow(owner)
    request = Search(mode='temporal', collections=['conversations'])
    shadow.tool(request, {'results': [{'ref': hit}], 'complete': complete})
    result = SimpleNamespace(cost_status='priced', cost_micro_usd=25)
    for lane, role in [(MAIN_LANE, 'plan'), (VERIFY_LANE, 'audit'), (VERIFY_LANE, 'falsify')]:
        shadow.observe({'model': lane, 'messages': [role]}, result)
    item = SimpleNamespace(id='one', kind='dismiss_person', fences={'a': 1}, payload=lambda: {'id': 'one'})
    session = SimpleNamespace(
        finish=True,
        rejections={},
        unavailable={},
        seed={},
        counters={'tool:report_defect': 0},
        staged={'one': item},
        records=SimpleNamespace(targets={'one'}),
        limits=SimpleNamespace(),
        context_window=SimpleNamespace(describe=lambda: window),
    )
    shadow.finish(session, [{'version': version}], {'one': votes})
    return shadow


def test_fresh_results_versions_owner_and_expiration():
    before = replay().snapshot
    assert before and before == replay().snapshot
    assert before != replay('other').snapshot
    assert before != replay(version='2').snapshot
    assert before != replay(hit='new').snapshot
    assert before != replay(window='tomorrow').snapshot
    assert replay(version=None).snapshot is None
    assert replay(complete=False).snapshot is None
    assert replay(votes=(True, None)).snapshot is None
    shadow = replay()
    for days in (-1, 1):
        shadow.prior(
            {'success': True, 'expires_at': datetime.now(timezone.utc) + timedelta(days=days)}, {'reuse_v1': before}
        )
        assert shadow.previous == (before if days > 0 else None)


@pytest.mark.parametrize('window,group', [('today', 'exact'), ('tomorrow', 'window_shift')])
def test_both_denominators_and_direction_of_differences(window, group):
    def counts():
        return [
            next(iter(dream_reuse.QUALITY.labels(group, name).collect())).samples[0].value
            for name in ('live', 'candidate', 'missed', 'stale')
        ]

    first = replay()
    second = replay(window=window, votes=(False, False))
    assert first.snapshot == replay(votes=(False, False)).snapshot
    accepted = {
        'proposed': {'edits': [{'key': 'one', 'policy': 'suggest'}]},
        'verifier_outcomes': {'split': 1},
        'outcomes': [],
    }
    rejected = {
        **accepted,
        'verifier_outcomes': {'disagree': 1},
        'outcomes': [{'key': 'one', 'status': 'verifier_disagree'}],
    }
    raw = {'success': True, 'expires_at': datetime.now(timezone.utc) + timedelta(days=1)}
    second.prior(raw, {**accepted, 'reuse_v1': first.snapshot})
    start = counts()
    second.record(rejected)
    middle = counts()
    assert [a - b for a, b in zip(middle, start)] == [0, 1, 0, 1]
    first.prior(raw, {**rejected, 'reuse_v1': second.snapshot})
    first.record(accepted)
    assert [a - b for a, b in zip(counts(), middle)] == [1, 0, 1, 0]
    end = counts()
    first.prior(raw, {**rejected, 'outcomes': [], 'reuse_v1': second.snapshot})
    first.record(accepted)
    assert counts() == end


def test_ineligible_owner_never_sampled(runtime, monkeypatch):
    monkeypatch.setenv(MODE, 'shadow')
    monkeypatch.setattr(dream_agent, 'may_be_eligible', lambda uid: False)
    monkeypatch.setattr(dream_reuse, 'start', lambda uid: pytest.fail('sampled before admission'))
    monkeypatch.setattr(dream_agent.dream_scheduler, 'remove_due', lambda uid: None)
    assert asyncio.run(dream_agent.run_pass(UID))['reason'] == 'ineligible'
