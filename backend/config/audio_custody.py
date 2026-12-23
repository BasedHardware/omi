"""Dark custody rollout; independent of the fleet archive cohort."""

import os

from config.flag_evaluations import record as record_evaluation
from config.policy.batch import cohort_bucket, parse_percent


def framed_pack(uid: str) -> bool:
    try:
        percent = float(os.getenv('AUDIO_CUSTODY_FRAMED_PERCENT', '0'))
    except ValueError:
        return False
    return bool(uid) and 0 < percent <= 100 and cohort_bucket(uid, 'audio-custody', bits=64) < percent


def gzip_manifest(uid: str) -> bool:
    """Writer only. Stay at 0 until every serving reader can decode gzip manifests."""
    percent = parse_percent(os.getenv('AUDIO_CUSTODY_MANIFEST_GZIP_PERCENT', '0'))
    selected = bool(uid and percent and cohort_bucket(uid, 'audio-custody-manifest-gzip', bits=64) < percent)
    record_evaluation('AUDIO_CUSTODY_MANIFEST_GZIP_PERCENT', selected)
    return selected


def single_pcm_copy(uid: str) -> bool:
    """Listen confirms committed originals; Pusher then stores a confirmed window as its chunk only."""
    percent = parse_percent(os.getenv('AUDIO_CUSTODY_SINGLE_PCM_PERCENT', '0'))
    selected = bool(uid and percent and cohort_bucket(uid, 'audio-custody-single-pcm') < percent)
    record_evaluation('AUDIO_CUSTODY_SINGLE_PCM_PERCENT', selected)
    return selected
