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


def elected(uid):
    raw = os.getenv('PENDANT_JOURNAL_ENROLL_PERCENT', '0')
    if raw not in {'1', '5', '10', '100'}:
        return False
    bucket = int.from_bytes(hashlib.sha256(('pendant-journal/v1:' + uid).encode()).digest()[:4], 'big') % 100
    return bucket < int(raw)


def shadow_enabled():
    return os.getenv('PENDANT_JOURNAL_SHADOW', '1').lower() not in ('0', 'false', 'off', 'no')


def batch_bucket_name():
    return os.environ.get('BUCKET_BATCH_PIPELINE', '')
