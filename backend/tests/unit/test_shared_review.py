"""Archive supervisor and dispatcher metric contracts."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from database import audio_purge
from utils.batch_pipeline import archive_followup as follow


def test_shared_review_uses_its_own_deadline(monkeypatch):
    monkeypatch.setattr(audio_purge, 'time', SimpleNamespace(monotonic=lambda: 100))
    assert audio_purge._ReviewBudget().until == 130
    owner = audio_purge._Needs(lambda name: False)
    assert not owner.any(['earlier'], own=False)
    assert owner.until == 110


def test_audio_dispatcher_alert_selects_overdue_and_error_only():
    charts = Path(__file__).resolve().parents[2] / 'charts' / 'monitoring'
    for path in ['alerts/go-batch.json', 'alert-rules.json']:
        rules = json.loads((charts / path).read_text())
        rule = next(rule for rule in rules if rule['uid'] == 'omi-go-session-audio-purge-overdue')
        expr = next(node['model']['expr'] for node in rule['data'] if node['refId'] == 'A')
        assert 'omi_go_session_audio_purge_passes_total{result=~"overdue|error"}' in expr


@pytest.mark.asyncio
@pytest.mark.parametrize('renewed', [True, False])
async def test_review_renews_leadership_while_the_account_is_busy(monkeypatch, renewed):
    release = asyncio.Event()
    finished = asyncio.Event()
    lease = SimpleNamespace(seconds_left=lambda: 20, acquire=Mock(return_value=renewed))
    clear = Mock()
    wait = asyncio.wait

    async def work(executor, fn, *args):
        if fn == follow.revisit_shared:
            await release.wait()
            finished.set()
        else:
            assert fn == lease.acquire
            release.set()
            return fn()

    async def tick(tasks, timeout):
        assert timeout == 10
        if release.is_set():
            return await wait(tasks)
        return set(), set(tasks)

    monkeypatch.setattr(follow, 'asyncio', SimpleNamespace(create_task=asyncio.create_task, wait=tick))
    monkeypatch.setattr(follow, 'run_blocking', work)
    monkeypatch.setattr(follow, 'clear_report', clear)
    await follow._review_with_lease(None, lease)
    lease.acquire.assert_called_once()
    assert finished.is_set() and clear.called == (not renewed)
