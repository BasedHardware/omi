import io
import json
import sys

import pytest

from scripts import late_wal_daily as daily

START = 1_704_067_200_000
HOUR = daily.HOUR
SOURCES = ['completed', 'responses', 'receipts', 'coverage', 'text']


def event(kind, elapsed=0, owner=1, card=1, session=1, span=1):
    data = dict(kind=kind, owner=owner, card=card, at_ms=START + elapsed)
    if kind != 'completed':
        data.update(session=session, span=span)
    return data


def export(*rows, **changes):
    header = dict(day='2024-01-01', from_ms=START, until_ms=START + 72 * HOUR, rows=len(rows), sources=SOURCES)
    header.update(changes)
    return [json.dumps(row) for row in (header, *rows)]


def test_completion_cohort_counts_unique_owners_cards_and_ranges_with_overlapping_causes():
    rows = [
        event('completed'),
        event('completed'),
        event('503', HOUR),
        event('503', HOUR),
        event('409', 24 * HOUR),
        event('503', 24 * HOUR, session=2),
        event('409', 24 * HOUR, span=2),
        event('completed', card=2),
        event('503', HOUR, card=2),
        event('completed', owner=2),
        event('409', 24 * HOUR, owner=2),
        event('completed', owner=3),
    ]
    summary = daily.report(export(*rows))
    assert summary['completed'] == dict(owners=3, cards=4)
    assert summary['at_least_1h']['either']['refused'] == dict(owners=2, cards=3, spans=5)
    assert summary['at_least_1h']['409']['refused'] == dict(owners=2, cards=2, spans=3)
    assert summary['at_least_1h']['503']['refused'] == dict(owners=1, cards=2, spans=3)
    assert summary['at_least_24h']['either']['refused'] == dict(owners=2, cards=2, spans=4)
    assert summary['at_least_24h']['503']['refused'] == dict(owners=1, cards=1, spans=1)
    assert summary['phone_stopped'] is None and summary['phone_daily'] is None


@pytest.mark.parametrize('hours', [1, 24])
def test_age_measured_from_settlement_not_midnight_or_last_audio(hours):
    settled = 24 * HOUR - 1
    exact = settled + hours * HOUR
    rows = [event('completed', settled), event('409', exact - 1), event('503', exact, span=2)]
    label = f'at_least_{hours}h'
    assert daily.report(export(*rows[:-1], until_ms=START + exact))[label] is None
    window = daily.report(export(*rows, until_ms=START + exact + 1))[label]
    assert window['409']['refused']['cards'] == 0
    assert window['503']['refused']['cards'] == 1


def test_2xx_does_not_prove_coverage_and_can_precede_a_further_refusal():
    rows = [event('completed'), event('503', HOUR), event('2xx', 2 * HOUR), event('409', 30 * HOUR)]
    report = daily.report(export(*rows))
    early = report['at_least_1h']['either']
    assert early['later_2xx']['cards'] == early['no_2xx_after_last_refusal']['cards'] == 1
    assert report['at_least_24h']['either']['later_2xx']['cards'] == 0
    for key in ('received', 'fully_covered', 'new_text'):
        assert early[key]['cards'] == 0


def test_exact_range_in_order_even_without_2xx_and_multiple_replays():
    rows = [
        event('completed'),
        event('503', HOUR),
        event('text', 6 * HOUR),
        event('received', 4 * HOUR),
        event('covered', 5 * HOUR),
        event('received', 2 * HOUR),
        event('text', 7 * HOUR),
        event('409', 20 * HOUR, span=2),
        event('2xx', 21 * HOUR, span=2),
        event('received', 27 * HOUR, span=2),
        event('text', 28 * HOUR, span=2),
    ]
    counts = daily.report(export(*rows))['at_least_1h']['either']
    assert counts['refused'] == counts['received'] == dict(owners=1, cards=1, spans=2)
    assert counts['fully_covered'] == counts['new_text'] == dict(owners=1, cards=1, spans=1)
    assert counts['no_2xx_after_last_refusal']['spans'] == counts['later_2xx']['spans'] == 1


def test_cross_owner_session_range_or_card_and_out_of_sequence_proofs_do_not_join():
    rows = [
        event('completed'),
        event('409', HOUR),
        event('received', HOUR),
        event('covered', 3 * HOUR),
        event('received', 4 * HOUR),
        event('text', 5 * HOUR),
        event('covered', 6 * HOUR, span=2),
        event('covered', 7 * HOUR, session=2),
        event('completed', card=2),
        event('covered', 7 * HOUR, card=2),
        event('completed', owner=2),
        event('covered', 7 * HOUR, owner=2),
    ]
    stages = daily.report(export(*rows))['at_least_1h']['either']
    assert stages['received']['spans'] == 1
    assert stages['fully_covered']['spans'] == stages['new_text']['spans'] == 0


def test_missing_feeds_are_unknown_and_empty_verified_feeds_are_zero():
    result = daily.report(export(sources=[]))
    assert result['completed'] is result['at_least_1h'] is result['at_least_24h'] is None
    assert daily.report(export(event('completed'), sources=['completed']))['at_least_1h'] is None
    assert daily.report(export(from_ms=START + 1))['completed'] is None
    assert daily.report(export())['at_least_1h']['either']['refused']['owners'] == 0
    partial = daily.report(export(event('completed'), event('409', HOUR), sources=SOURCES[:3]))
    stages = partial['at_least_1h']['409']
    assert stages['received']['owners'] == 0
    assert stages['fully_covered'] is stages['new_text'] is None


@pytest.mark.parametrize(
    'lines',
    [
        [],
        export(rows=1),
        export(event('503', HOUR)),
        export(event('completed'), event('completed', 1)),
        export(event('completed', 24 * HOUR)),
        export(event('completed'), event('503', 72 * HOUR)),
        export(event('completed', card=2), event('completed')),
        export(event('completed', owner=2), event('completed')),
        export(event('completed', owner=True)),
        export(event('completed'), event('503', HOUR, span=0)),
        export(event('completed'), event('received', HOUR), sources=['completed']),
        export(event('completed'), event('other')),
        export({**event('completed'), 'uid': 'private-no-echo'}),
        export(event('completed', owner='private-no-echo')),
        export(event('completed'))[:1] + ['{"kind":"private-no-echo","kind":"completed"}'],
        export() + ['not-json private-no-echo'],
    ],
)
def test_incomplete_or_bad_exports_never_print_partial_metrics_or_private_data(lines, monkeypatch, capsys):
    monkeypatch.setattr(sys, 'stdin', io.StringIO('\n'.join(lines)))
    assert daily.main() == 2
    out = capsys.readouterr()
    assert not out.out and 'private-no-echo' not in out.err and 'No counts emitted' in out.err


def test_no_ordinals_in_aggregate_stdout(monkeypatch, capsys):
    lines = export(event('completed', owner=123456), event('503', HOUR, owner=123456, session=987654))
    monkeypatch.setattr(sys, 'stdin', io.StringIO('\n'.join(lines)))
    assert daily.main() == 0
    out = capsys.readouterr()
    assert '123456' not in out.out and '987654' not in out.out and not out.err
    assert json.loads(out.out)['completed'] == dict(owners=1, cards=1)


def stopped(installation, **extra):
    return dict(kind='phone_stopped', installation=installation, deadline_ms=-1) | extra


def test_phone_snapshot_counts_installations_not_owners_files_or_profiles(capsys, monkeypatch):
    rows = [
        event('completed', owner=1),
        event('completed', owner=2),
        stopped(12345, reason='privacy'),
        stopped(12345, reason='privacy'),
        stopped(12345, reason='temporary_503'),
        dict(kind='phone_daily', installation=12345),
        dict(kind='phone_daily', installation=12345),
        stopped(12346),
        stopped(12346, reason=None),
        stopped(12347, reason='unexpected-private-value'),
        stopped(12348, reason='account_sync_disabled'),
        stopped(12349, reason='byok'),
        dict(kind='phone_daily', installation=12350),
    ]
    data = export(*rows, sources=['completed', 'phone_stopped', 'phone_daily'])
    monkeypatch.setattr(sys, 'stdin', io.StringIO('\n'.join(data)))
    assert daily.main() == 0
    out = capsys.readouterr()
    assert not out.err and '12345' not in out.out and 'unexpected-private-value' not in out.out
    result = json.loads(out.out)
    assert result['completed']['owners'] == 2
    assert result['phone_daily'] == 2
    assert result['phone_stopped'] == 5
    assert result['phone_stopped_by_reason'] == {
        'temporary_503': 1,
        'privacy': 1,
        'byok': 1,
        'account_sync_disabled': 1,
        'unknown': 2,
    }


def test_phone_snapshot_missing_and_empty_are_different():
    missing = daily.report(export())
    assert missing['phone_stopped_by_reason'] is None
    snapshot = daily.report(export(sources=['phone_stopped']))
    assert snapshot['phone_stopped'] == 0 and snapshot['phone_daily'] is None
    assert all(value == 0 for value in snapshot['phone_stopped_by_reason'].values())
    assert daily.report(export(stopped(1), sources=['phone_stopped']))['phone_stopped_by_reason']['unknown'] == 1


@pytest.mark.parametrize(
    'rows',
    [
        [stopped(1, deadline_ms=100)],
        [stopped(1, deadline_ms=-1.0)],
        [stopped(2), stopped(1)],
        [stopped(True)],
        [stopped(2, owner=1)],
        [stopped('private-no-echo')],
    ],
)
def test_phone_snapshot_rejects_wrong_states_or_installation_order(rows):
    with pytest.raises(ValueError):
        daily.report(export(*rows, sources=['phone_stopped']))
