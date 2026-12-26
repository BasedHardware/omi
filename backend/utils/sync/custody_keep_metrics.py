"""Keep-source canary telemetry (SCA-10304): closed labels only, never identifiers.

``omi_sync_bridge_kept_source_total`` counts every keep before log sampling, by the setting
entry that admitted the owner. ``omi_sync_custody_cohort_signals_total`` splits a few guard
signals by the same cohort; membership only, never proof that a keep caused the event.
"""

from contextlib import suppress
import logging

from prometheus_client import Counter

from config.sync_finalize import ADMISSIONS as CUSTODY_KEEP_ADMISSIONS
from config.sync_finalize import COHORTS as CUSTODY_KEEP_COHORTS
from config.sync_finalize import custody_keep_cohort

logger = logging.getLogger(__name__)

# Independent of label lookup on either event counter. A nonzero value
# invalidates coverage even if the affected event series still reads zero.
OMI_SYNC_CUSTODY_TELEMETRY_ERRORS_TOTAL = Counter(
    'omi_sync_custody_telemetry_errors_total',
    'Lost keep-source keep or cohort observations. Treat affected windows as unknown.',
)

# Unsampled keep count for the keep-source canary. The INFO log line is
# kept at 10% by the _Default exclusion, so it cannot certify volume.
OMI_SYNC_BRIDGE_KEPT_SOURCE_TOTAL = Counter(
    'omi_sync_bridge_kept_source_total',
    (
        'Sync-bridge folds refused by v3 custody whose source was kept for an admitted owner, one per keep. '
        'Labels are a closed set: reason=v3_custody and admission=fixed_tag|percent|wildcard '
        '(the setting entry that admitted the owner; a listed tag wins over pct and *, pct wins over *). '
        'Refusals for owners not admitted are not counted. Never labeled by uid or conversation id.'
    ),
    ['reason', 'admission'],
)

# Guard signals split by keep-source cohort membership. cohort is a closed
# label derived from the same admission rule; it marks membership, not that a keep
# caused the event. Compare per-cohort ratios, never absolute counts.
OMI_SYNC_CUSTODY_COHORT_SIGNALS_TOTAL = Counter(
    'omi_sync_custody_cohort_signals_total',
    (
        'Keep-source canary guard events by owner cohort. Labels are closed sets: '
        'cohort=fixed_tag|percent|wildcard|other and '
        'signal=summary_first|summary_rewrite|manual_end_home_visible|manual_end_home_hidden|summary_ready_push_sent. '
        'Never labeled by uid, conversation id, or content.'
    ),
    ['cohort', 'signal'],
)
CUSTODY_COHORT_SIGNALS = (
    'summary_first',
    'summary_rewrite',
    'manual_end_home_visible',
    'manual_end_home_hidden',
    'summary_ready_push_sent',
)
for _admission in CUSTODY_KEEP_ADMISSIONS:
    OMI_SYNC_BRIDGE_KEPT_SOURCE_TOTAL.labels(reason='v3_custody', admission=_admission)
for _cohort in CUSTODY_KEEP_COHORTS:
    for _signal in CUSTODY_COHORT_SIGNALS:
        OMI_SYNC_CUSTODY_COHORT_SIGNALS_TOTAL.labels(cohort=_cohort, signal=_signal)


def _lost_observation() -> None:
    # Never forward the exception or caller data, even when the registry fails.
    try:
        OMI_SYNC_CUSTODY_TELEMETRY_ERRORS_TOTAL.inc()
    except Exception:
        with suppress(Exception):
            logger.warning('event=sync_custody_telemetry outcome=unknown')


def record_custody_keep(admission: str) -> None:
    """Best effort: a counter failure never interrupts the admitted keep."""
    try:
        if admission not in CUSTODY_KEEP_ADMISSIONS:
            _lost_observation()
            return
        OMI_SYNC_BRIDGE_KEPT_SOURCE_TOTAL.labels(reason='v3_custody', admission=admission).inc()
    except Exception:
        _lost_observation()


def record_custody_cohort_signal(uid: str, signal: str) -> None:
    """Best effort: telemetry never fails the caller."""
    try:
        if signal not in CUSTODY_COHORT_SIGNALS:
            _lost_observation()
            return
        OMI_SYNC_CUSTODY_COHORT_SIGNALS_TOTAL.labels(cohort=custody_keep_cohort(uid), signal=signal).inc()
    except Exception:
        _lost_observation()
