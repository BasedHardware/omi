"""Post-commit fresh ambient observations. No production data reads or labels."""

from prometheus_client import Histogram

from config import batch_pipeline_ambient as ambient

BUCKETS = (1, 2, 5, 10, 20, 30, 45, 60, 90, 120, 150, 180, 300, 600, 1800, 3600, 86400)
ADMITTED_TO_TEXT = Histogram(
    'omi_batch_pipeline_fresh_ambient_admitted_to_text_seconds',
    'Unit admission to first committed speech assignment for fresh ambient audio',
    buckets=BUCKETS,
)
READY_TO_COMMIT = Histogram(
    'omi_batch_pipeline_fresh_ambient_ready_to_commit_seconds',
    'Fresh ambient transcript ready to ordered commit, observed at first text assignment',
    buckets=BUCKETS,
)
END_TO_SUMMARY = Histogram(
    'omi_batch_pipeline_fresh_ambient_end_to_summary_seconds',
    'Last speech to first durable usable summary for fresh ambient conversations',
    buckets=BUCKETS,
)


def observe_text(job, entry, assigned, now):
    if not job or not ambient.fresh_job(job) or ambient.deliberate(assigned):
        return
    if any(part.get('conversation_id') for part in (entry.get('projection_parts') or {}).values()):
        return
    if now < job['enqueued_at']:
        return
    ADMITTED_TO_TEXT.observe(now - job['enqueued_at'])
    ready, committed = ambient.seconds(job.get('ready_at')), ambient.seconds(entry.get('committed_at'))
    if ready and committed and ready <= committed:
        READY_TO_COMMIT.observe(committed - ready)


def summary_seconds(row, now):
    clock = ambient.source_clock(row)
    if not clock or not ambient.fresh(clock['end'], clock['admitted']) or clock['admitted'] > now:
        return None
    # The admission stamp selects the cohort only. Never subtract upload, ASR or grouping time.
    end = ambient.seconds(row.get('last_speech_at')) or ambient.seconds(row.get('finished_at'))
    if end and end <= now:
        return now - end
    return None
