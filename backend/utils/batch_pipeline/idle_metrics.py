from prometheus_client import Counter

FIRST_OPEN = Counter('omi_idle_backlog_first_open_total', 'Claimed idle first opens granted an exemption')
BILLED = Counter(
    'omi_batch_idle_backlog_billed_seconds_total', 'Committed idle seconds by relative billing period', ['period']
)


def observe_billing(accounting, now):
    from config.batch_idle_backlog import capture_period

    if not accounting or accounting.get('source_deleted'):
        return
    previous = accounting.get('previous_idle') or {}
    for period, total in (accounting.get('idle_seconds') or {}).items():
        delta = int(total) - int(previous.get(period, 0))
        if delta > 0:
            BILLED.labels('current' if period == capture_period(now) else 'closed').inc(delta)
