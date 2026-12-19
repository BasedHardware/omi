"""Paid-owner Dream eligibility: every paid owner plus the listed owners."""

import pytest

from config import dream_agent

PAID = {'subscription': {'plan': next(iter(sorted(dream_agent.PAID_PLAN_IDS)))}}
FREE = {'subscription': {'plan': 'basic'}}
UIDS = ['synthetic-owner-' + str(index) for index in range(400)]


@pytest.fixture
def paid(monkeypatch):
    monkeypatch.setenv('DREAM_AGENT_ELIGIBILITY', 'paid')
    monkeypatch.setattr(dream_agent, 'allowlist_uids', lambda: ['synthetic-listed-owner'])
    monkeypatch.setattr(dream_agent, '_allowlisted', lambda uid: pytest.fail('paid policy must not read per owner'))
    return monkeypatch


def test_paid_policy_admits_every_paid_owner(paid):
    assert all(dream_agent.eligible(uid, PAID) for uid in UIDS)
    assert not any(dream_agent.eligible(uid, FREE) for uid in UIDS)


def test_listed_owner_stays_eligible_without_paid_plan(paid):
    assert dream_agent.may_be_eligible('synthetic-listed-owner')
    assert dream_agent.eligible('synthetic-listed-owner', FREE)
    assert not dream_agent.eligible('synthetic-listed-owner', {**PAID, 'deleted': True})
