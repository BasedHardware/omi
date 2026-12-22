from fastapi import Request

from utils import trial_reminder_tasks as reminders

NOW = 1_794_000_000
DAY = 86_400
HANDLER = 'https://backend-integration.test/v2/internal/payments/trial-ending-reminder/run'


def _trial(**changes):
    subscription = {
        'id': 'sub_trial_1',
        'status': 'trialing',
        'trial_end': NOW + 3 * DAY,
        'metadata': {'uid': 'uid_1'},
        'cancel_at_period_end': False,
        'collection_method': 'charge_automatically',
        'items': {
            'data': [
                {
                    'price': {'id': 'price_pro_year', 'recurring': {'interval': 'year'}},
                }
            ]
        },
    }
    subscription.update(changes)
    return subscription


def _configure(monkeypatch, enqueue):
    monkeypatch.setenv(reminders.ENABLED_ENV, 'true')
    monkeypatch.setenv(reminders.QUEUE_ENV, 'trial-ending-reminders')
    monkeypatch.setenv(reminders.HANDLER_URL_ENV, HANDLER)
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_ANNUAL_PRICE_ID', 'price_pro_year')
    monkeypatch.delenv(reminders.AUDIENCE_ENV, raising=False)
    monkeypatch.setattr(reminders.cloud_tasks, 'enqueue_named_task', enqueue)


def test_schedule_uses_t_minus_48_hours_and_a_stable_task_key(monkeypatch):
    calls = []

    def enqueue(queue, url, name, payload, **kwargs):
        calls.append((queue, url, name, payload, kwargs))
        return True

    _configure(monkeypatch, enqueue)
    assert reminders.schedule('uid_1', _trial(), now=NOW) == 'scheduled'
    assert calls == [
        (
            'trial-ending-reminders',
            HANDLER,
            f'trial-ending-sub_trial_1-{NOW + 3 * DAY}',
            {'uid': 'uid_1', 'subscription_id': 'sub_trial_1', 'trial_end': NOW + 3 * DAY},
            {'audience': HANDLER, 'schedule_at': NOW + DAY},
        )
    ]


def test_eligible_trial_inside_48_hours_is_scheduled_immediately(monkeypatch):
    scheduled_at = []
    monkeypatch.setenv(reminders.ENABLED_ENV, 'true')
    monkeypatch.setenv(reminders.QUEUE_ENV, 'trial-ending-reminders')
    monkeypatch.setenv(reminders.HANDLER_URL_ENV, HANDLER)
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_ANNUAL_PRICE_ID', 'price_pro_year')
    monkeypatch.setattr(
        reminders.cloud_tasks,
        'enqueue_named_task',
        lambda *args, **kwargs: scheduled_at.append(kwargs['schedule_at']) or True,
    )
    assert reminders.schedule('uid_1', _trial(trial_end=NOW + DAY), now=NOW) == 'scheduled'
    assert scheduled_at == [NOW]


def test_long_trial_waits_for_a_later_stripe_event_before_scheduling(monkeypatch):
    called = []
    _configure(monkeypatch, lambda *args, **kwargs: called.append(args) or True)
    assert reminders.schedule('uid_1', _trial(trial_end=NOW + 45 * DAY), now=NOW) == 'deferred'
    assert called == []


def test_schedule_suppresses_disabled_and_ineligible_subscriptions(monkeypatch):
    called = []
    monkeypatch.setattr(reminders.cloud_tasks, 'enqueue_named_task', lambda *args, **kwargs: called.append(args))
    monkeypatch.delenv(reminders.ENABLED_ENV, raising=False)
    assert reminders.schedule('uid_1', _trial(), now=NOW) == 'disabled'

    monkeypatch.setenv(reminders.ENABLED_ENV, 'true')
    monkeypatch.setenv(reminders.QUEUE_ENV, 'trial-ending-reminders')
    monkeypatch.setenv(reminders.HANDLER_URL_ENV, HANDLER)
    monkeypatch.setenv('STRIPE_UNLIMITED_V2_ANNUAL_PRICE_ID', 'price_pro_year')
    for subscription in (
        _trial(trial_end=NOW),
        _trial(cancel_at_period_end=True),
        _trial(metadata={'uid': 'someone-else'}),
        _trial(status='active'),
        _trial(items={'data': [{'price': {'recurring': {'interval': 'month'}}}]}),
    ):
        assert reminders.schedule('uid_1', subscription, now=NOW) == 'ineligible'
    assert called == []


def test_named_task_duplicate_is_a_successful_retry(monkeypatch):
    _configure(monkeypatch, lambda *args, **kwargs: False)
    assert reminders.schedule('uid_1', _trial(), now=NOW) == 'duplicate'


def test_verifier_uses_the_configured_audience_and_shared_invoker(monkeypatch):
    captured = {}

    def verify(request, *, audience, invoker_sa):
        captured.update(audience=audience, invoker_sa=invoker_sa)
        return 2

    monkeypatch.setenv(reminders.HANDLER_URL_ENV, HANDLER)
    monkeypatch.setenv('SYNC_TASKS_INVOKER_SA', 'tasks@example.test')
    monkeypatch.setattr(reminders.cloud_tasks, 'verify_configured_cloud_tasks_oidc', verify)
    request = Request({'type': 'http', 'headers': [], 'path': reminders.TASK_PATH})
    assert reminders.verify_task(request) == 2
    assert captured == {'audience': HANDLER, 'invoker_sa': 'tasks@example.test'}
