import logging

from prometheus_client import Counter

logger = logging.getLogger(__name__)
FIRST_OPEN = Counter('omi_idle_backlog_first_open_total', 'Claimed idle first opens granted an exemption')
BILLED = Counter(
    'omi_batch_idle_backlog_billed_seconds_total', 'Committed idle seconds by relative billing period', ['period']
)
LATE_PART = Counter(
    'omi_batch_late_part_unbilled_seconds_total',
    'Committed speech seconds of late partial-recording pages, not charged',
)
LATE_PART_CHARGED = Counter(
    'omi_batch_late_part_charged_seconds_total',
    'Charged speech seconds of partial-recording pages that are late or may be, by missing proof',
    ['reason', 'plan'],
)


def observe_billing(accounting, now):
    from config.batch_idle_backlog import capture_period

    if not accounting or accounting.get('source_deleted'):
        return
    for period, delta in (accounting.get('idle_billed') or {}).items():
        BILLED.labels('current' if period == capture_period(now) else 'closed').inc(delta)
    if accounting.get('late_part_seconds'):
        LATE_PART.inc(accounting['late_part_seconds'])
        logger.info('event=batch_late_part_unbilled seconds=%d', accounting['late_part_seconds'])
    if accounting.get('late_part_charged'):
        reason, plan = accounting['late_part_charged']
        LATE_PART_CHARGED.labels(reason, plan).inc(accounting['billing_delta'])
