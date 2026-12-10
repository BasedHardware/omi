"""Serving-stage configuration for journal registration, routing and ingress observation."""

import hashlib
import os

from database.pendant_journal_page import IntakeDenied
from utils.sync.stage import current_stage


def stage_name():
    stage = current_stage()
    if stage in ('offline', 'local') and os.environ.get('FIRESTORE_EMULATOR_HOST', '').split(':')[0] in (
        '127.0.0.1',
        'localhost',
    ):
        return 'dev'
    if stage not in ('dev', 'prod'):
        raise IntakeDenied('unknown serving stage')
    return stage


# Enrollment stays closed in code until two custody gaps found in review of #27957 are fixed:
# F1, a journal erasure whose GCS outcome is unknown leaves the owner's destructive gate
# remote_inflight with no settlement path for kind 'pendant_original_erasure';
# F2, quarantine_fenced, projection privacy and scheduler probes ignore journal_generation,
# so a revoked journal job keeps merge_pending forever. The fixing PR flips this.
# PENDANT_JOURNAL_ENROLL_PERCENT alone cannot open enrollment; the shadow is unaffected.
ENROLLMENT_UNLOCKED = False


def elected(uid):
    if not ENROLLMENT_UNLOCKED:
        return False
    raw = os.getenv('PENDANT_JOURNAL_ENROLL_PERCENT', '0')
    if raw not in {'1', '5', '10', '100'}:
        return False
    bucket = int.from_bytes(hashlib.sha256(('pendant-journal/v1:' + uid).encode()).digest()[:4], 'big') % 100
    return bucket < int(raw)


def shadow_enabled():
    return os.getenv('PENDANT_JOURNAL_SHADOW', '1').lower() not in ('0', 'false', 'off', 'no')


def batch_bucket_name():
    return os.environ.get('BUCKET_BATCH_PIPELINE', '')
