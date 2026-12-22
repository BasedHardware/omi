"""Scheduled recovery outcomes. Scanning and intentionally skipping a row are not attempts."""

from prometheus_client import Counter, Gauge

ATTEMPTED = Counter('omi_recovery_attempted_total', 'Recovery actions attempted', ['component'])
SUCCEEDED = Counter('omi_recovery_succeeded_total', 'Recovery actions that advanced work', ['component'])
FAILED = Counter('omi_recovery_failed_total', 'Recovery action or pass errors', ['component'])
LAST_SUCCESS = Gauge(
    'omi_recovery_last_success_timestamp_seconds', 'Last forward progress in a recovery component', ['component']
)


def record(component: str, succeeded: int, failed: int) -> None:
    ATTEMPTED.labels(component).inc(succeeded + failed)
    SUCCEEDED.labels(component).inc(succeeded)
    FAILED.labels(component).inc(failed)
    last_success = LAST_SUCCESS.labels(component)
    if succeeded:
        last_success.set_to_current_time()
