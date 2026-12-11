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


# Code-level enrollment lock. It stayed closed until stuck journal erasures could settle
# (pendant_journal_erasure.settle_stuck_erasure), every settling fence and scheduler probe honoured
# journal_generation (pendant_journal_intake.check_journal_generation), and the serving path refused
# new ranges from an owner who entered the Go Batch cohort after enrolling
# (pendant_journal_service.repository, serving=True). Set False to close enrollment regardless of
# PENDANT_JOURNAL_ENROLL_PERCENT; the shadow is unaffected.
ENROLLMENT_UNLOCKED = True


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
