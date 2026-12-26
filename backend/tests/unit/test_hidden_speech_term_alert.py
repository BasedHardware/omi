"""An agent hears of hidden speech that is late to be erased while days are left (omi-hidden-speech-term-late)."""

import json
import re
from pathlib import Path

import pytest

from scripts.alert_backtest import evaluate, metric_names, rules, seconds
from utils.conversations.v3 import metrics
from utils.conversations.v3.deleted_copies import LEAST, TERM

REPO = Path(__file__).resolve().parents[3]
MONITORING = REPO / 'backend/charts/monitoring'
GO = REPO / 'backend-go/internal/adapters'
RULE = rules()['omi-hidden-speech-term-late']
BUILDER = (metrics.HIDDEN_SPEECH_LATE, metrics.SWEEP_STEPS)
QUERIES = {node['refId']: node['model']['expr'] for node in RULE['data'] if node['datasourceUid'] == 'gmp-cloud-run'}


@pytest.mark.parametrize(
    'rows_late,looks_late,sweeps,looks,finished,expected',
    [
        (0, 0, 900, 290, 290, 0),
        (0, 0, 900, 0, 0, 0),  # The backend does not have the phase yet.
        (3600, 0, 900, 290, 290, 1),  # Words in workerd are late.
        (0, 1, 900, 290, 290, 1),  # A recording is late.
        (0, 0, 900, 290, 0, 1),  # The phase never gets to its end, or every sweep dies before it.
        (0, 0, 0, 0, 0, 1),  # Nothing sweeps at all.
    ],
)
def test_it_fires_when_something_is_late_or_nobody_looks(rows_late, looks_late, sweeps, looks, finished, expected):
    values = {'A': rows_late, 'B': looks_late, 'C': sweeps, 'D': looks, 'E': finished}
    assert evaluate(RULE, {ref: {(): [value]} for ref, value in values.items()})[()] == expected
    assert RULE['labels']['tier'] == RULE['labels']['audience'] == 'agent' and seconds(RULE['for']) < 3600


def test_the_correct_waits_do_not_fire():
    left_out = re.search(r'reason!~"([^"]*)"', QUERIES['B'])
    assert left_out is not None
    waits = set(left_out[1].split('|'))
    reasons = {sample.labels['reason'] for family in metrics.HIDDEN_SPEECH_LATE.collect() for sample in family.samples}
    assert waits == {'legal_hold', 'owner_deleting', 'listed', 'go_waits'} and waits < reasons
    stuck = {'no_list', 'mark_gone', 'pass_owed', 'sound_waits', 'part_waits', 'not_finished', 'not_erased', 'failed'}
    assert reasons - waits == {*stuck, 'not_looked_at'}


def test_it_reads_what_the_services_publish():
    named = set().union(*(metric_names(expr) for expr in QUERIES.values()))
    assert named == {
        'omi_session_privacy_pending_age_seconds',
        'omi_session_privacy_purge_failures_total',
        'omi_conversations_v3_hidden_speech_late_total',
        'omi_conversations_v3_sweep_steps_total',
    }
    worker = (REPO / 'backend-go/cmd/workerd/session_privacy_purge.go').read_text()
    assert '"omi_session_privacy_pending_age_seconds"' in worker and 'WithLabelValues("hidden_term")' in worker
    # A look that cannot read the age leaves the last one, so its failures count too.
    assert '"omi_session_privacy_purge_failures_total"' in worker and 'WithLabelValues("age_read", ' in worker
    families = {family.name + '_total' for metric in BUILDER for family in metric.collect()}
    assert {name for name in named - families if not name.startswith('omi_session_privacy_')} == set()
    combined = {rule['uid']: rule for rule in json.loads((MONITORING / 'alert-rules.json').read_text())}
    assert combined[RULE['uid']] == RULE


def test_both_parts_end_with_days_to_spare_before_the_thirtieth():
    """The alert fires a day after the longest term, and the end is tried again every day."""
    stored = (GO / 'sessionstore/hidden_speech.go').read_text()
    hours = {name: int(count) for name, count in re.findall(r'(hiddenTerm|hiddenLeast)\s+= "(\d+) hours"', stored)}
    assert hours == {'hiddenTerm': TERM.days * 24, 'hiddenLeast': LEAST.days * 24}
    late = re.search(r'hiddenTermLate\s+= "(\d+) days"', (GO / 'sessionprivacy/purge_backlog.go').read_text())
    assert late is not None and int(late[1]) == TERM.days + 1
    assert LEAST < TERM and TERM.days + 1 + 3 <= 30
