"""Process-local attempts. Import and call only after a retry has committed."""

from prometheus_client import Counter

from config.record_drain import TAIL_NOT_DURABLE

CHECKS = Counter('omi_record_wait_checks_total', 'Committed recording wait retries by reason', ['reason'])


def reason(error, barrier_open, result):
    if barrier_open:
        return 'open_barrier'
    if isinstance(error, ValueError) and error.args == (TAIL_NOT_DURABLE,):
        labels = getattr(error, 'tail_labels', None)
        if isinstance(labels, tuple) and len(labels) == 4 and labels[3] == 'past_committed_audio':
            return 'past_committed_audio'
        return 'other_tail'
    if error is None and isinstance(result, dict) and result.get('outcome') == 'partial':
        return 'partial'
    return 'unknown'
