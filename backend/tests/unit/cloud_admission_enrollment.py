"""Explicit per-user cloud admission enrolment for tests (the env switch alone enrols nobody)."""

from utils import omi_flags

KEY = 'cloud_admission_gate'


class _Everyone(frozenset):
    def __contains__(self, item):
        return True


def set_rule(monkeypatch, rule):
    rules = {} if rule is None else {KEY: rule}
    monkeypatch.setattr(omi_flags, 'snapshot', lambda: omi_flags.Snapshot(1, rules))
    monkeypatch.setattr(omi_flags, 'snapshot_age_seconds', lambda: 0.0)


def enroll_named(monkeypatch, *uids):
    set_rule(monkeypatch, omi_flags.FlagRule(key=KEY, active=True, allow_uids=frozenset(uids)))


def enroll_everyone_named(monkeypatch):
    """Every uid is on the allow list: tests that exercise the full policy for whoever they use."""
    set_rule(monkeypatch, omi_flags.FlagRule(key=KEY, active=True, allow_uids=_Everyone()))


def enroll_percent(monkeypatch, percent):
    set_rule(monkeypatch, omi_flags.FlagRule(key=KEY, active=True, rollout_percentage=percent))


def enroll_full(monkeypatch, percent=100, **kwargs):
    payload = '{"full_rollout_percentage": %s}' % percent
    set_rule(monkeypatch, omi_flags.FlagRule(key=KEY, active=True, payload=payload, **kwargs))
