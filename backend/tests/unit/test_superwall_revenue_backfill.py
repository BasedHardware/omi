"""scripts/superwall_revenue_backfill.py: dry run by default, same builder as the webhook."""

import time

import pytest

from scripts import superwall_revenue_backfill as backfill
from utils import superwall_revenue as sw

MONTHLY = 'price_fixture_pro_monthly'
NOW = int(time.time())
START = NOW - 3600
END = START + 31 * 86400


class _Listing(list):
    def auto_paging_iter(self):
        return iter(self)


class _Object(dict):
    def to_dict_recursive(self):
        return dict(self)


def _subscription(sub_id, uid, marked):
    metadata = {'uid': uid, 'sub_type': 'unlimited'} | ({'superwall': '1'} if marked else {})
    return _Object(
        id=sub_id,
        status='active',
        metadata=metadata,
        current_period_start=START,
        current_period_end=END,
        trial_start=None,
        trial_end=None,
        latest_invoice=f'in_{sub_id}',
        items={'data': [{'price': {'id': MONTHLY, 'recurring': {'interval': 'month', 'interval_count': 1}}}]},
    )


def _paid(sub_id, uid, marked, livemode=False):
    subscription = _subscription(sub_id, uid, marked)
    return _Object(
        id=f'evt_{sub_id}',
        type='invoice.paid',
        created=START + 5,
        livemode=livemode,
        data={
            'object': {
                'id': f'in_{sub_id}',
                'billing_reason': 'subscription_create',
                'currency': 'usd',
                'subscription': sub_id,
                'subscription_details': {'metadata': subscription['metadata']},
                'total': 2999,
                'total_excluding_tax': 2999,
                'lines': {
                    'has_more': False,
                    'data': [
                        {
                            'amount': 2999,
                            'period': {'start': START, 'end': END},
                            'price': subscription['items']['data'][0]['price'],
                        }
                    ],
                },
            }
        },
    )


@pytest.fixture
def stripe_account(monkeypatch):
    """Two paid subscriptions: one marked, one sold before the marker to an account in the layer."""
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_MONTHLY_PRICE_ID', MONTHLY)
    monkeypatch.setenv('STRIPE_API_KEY', 'test-stripe-key-not-real')
    monkeypatch.setenv(sw.API_KEY_ENV, 'test-key-not-real')
    subscriptions = {
        'sub_marked': _subscription('sub_marked', 'uid-marked', True),
        'sub_gap': _subscription('sub_gap', 'uid-gap', False),
        'sub_other': _subscription('sub_other', 'uid-other', False),
    }
    state = {'events': [_paid('sub_gap', 'uid-gap', False), _paid('sub_marked', 'uid-marked', True)], 'marked': []}
    state['events'].append(_paid('sub_other', 'uid-other', False))
    sent = []

    monkeypatch.setattr(backfill.stripe.Event, 'list', lambda **kw: _Listing(state['events']))
    monkeypatch.setattr(backfill.stripe.Subscription, 'list', lambda **kw: _Listing(subscriptions.values()))
    monkeypatch.setattr(backfill.stripe.Subscription, 'retrieve', lambda sub_id: subscriptions[sub_id])
    monkeypatch.setattr(
        backfill.stripe.Subscription, 'modify', lambda sub_id, **kw: state['marked'].append((sub_id, kw['metadata']))
    )
    monkeypatch.setattr(backfill.omi_flags, 'in_superwall_paywall_layer', lambda uid: uid == 'uid-gap')

    async def post(events):
        sent.append(events)
        return {'accepted': len(events), 'rejected': 0}

    monkeypatch.setattr(sw, 'post_events', post)
    return state, sent


SINCE = ['--since', str(NOW - 7200)]


def test_dry_run_is_the_default_and_prints_no_account_id(stripe_account, capsys):
    _state, sent = stripe_account
    assert backfill.main(SINCE) == 0
    out = capsys.readouterr().out
    assert sent == []
    assert 'evt_sub_marked:initial_purchase' in out and '29.99 USD' in out
    assert 'dry run: nothing sent' in out
    assert 'uid-marked' not in out and 'evt_sub_gap' not in out


def test_apply_sends_only_marked_subscriptions(stripe_account):
    _state, sent = stripe_account
    assert backfill.main(SINCE + ['--apply']) == 0
    ((batch,),) = [sent]
    assert [event['app_user_id'] for event in batch] == ['uid-marked']


def test_adopting_the_layer_reports_and_marks_pre_marker_subscriptions(stripe_account):
    state, sent = stripe_account
    assert backfill.main(SINCE + ['--adopt-layer', '--write-marker', '--apply']) == 0
    assert sorted(event['app_user_id'] for event in sent[0]) == ['uid-gap', 'uid-marked']
    assert state['marked'] == [('sub_gap', {'superwall': '1'})]


def test_partial_rejection_leaves_adoption_replayable(stripe_account, monkeypatch):
    state, sent = stripe_account
    args = SINCE + ['--adopt-layer', '--write-marker', '--apply']

    async def reject_one(events):
        sent.append(events)
        return {'accepted': len(events) - 1, 'rejected': 1}

    with monkeypatch.context() as partial:
        partial.setattr(sw, 'post_events', reject_one)
        assert backfill.main(args) == 1
    assert state['marked'] == []
    assert backfill.main(args) == 0
    assert sent[0] == sent[1]
    assert state['marked'] == [('sub_gap', {'superwall': '1'})]


def test_adoption_without_apply_writes_nothing(stripe_account, capsys):
    state, sent = stripe_account
    assert backfill.main(SINCE + ['--adopt-layer']) == 0
    assert sent == [] and state['marked'] == []
    assert '1 pre-marker subscription(s) adopted' in capsys.readouterr().out


def test_live_events_need_an_explicit_production_flag(stripe_account, capsys):
    state, sent = stripe_account
    state['events'] = [_paid('sub_marked', 'uid-marked', True, livemode=True)]
    assert backfill.main(SINCE + ['--apply']) == 2
    assert sent == []
    assert backfill.main(SINCE + ['--apply', '--production']) == 0
    assert sent[0][0]['environment'] == 'production'
    assert 'reporting_since' in capsys.readouterr().out


@pytest.mark.parametrize(
    'argv',
    [
        ['--since', str(NOW - 40 * 86400)],
        SINCE + ['--write-marker'],
        SINCE + ['--until', str(NOW - 9000)],
        ['--since', '2026-12-09T00:00:00'],
    ],
)
def test_refused_arguments(stripe_account, argv):
    with pytest.raises(SystemExit):
        backfill.main(argv)


def test_times():
    assert backfill.parse_time('2026-12-09T00:00:00Z') == 1796774400
    assert backfill.parse_time('1796774400') == 1796774400
