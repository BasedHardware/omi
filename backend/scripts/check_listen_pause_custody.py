"""Release-only veto after a drained Listen trial. Read one aggregate, never write or print identifiers."""

import argparse
from datetime import datetime, timezone
import os

from google.cloud import firestore

from database.operator_firestore import operator_firestore_database
from database.record_pause_custody import enabled
from utils.staging_fence import PROD_FIRESTORE_PROJECT


def check(baseline: str) -> bool:
    if not enabled() or os.getenv('FIRESTORE_EMULATOR_HOST'):
        return False
    try:
        start = datetime.fromisoformat(baseline)
        if start.utcoffset() is None or start > datetime.now(timezone.utc):
            return False
        client = firestore.Client(
            project=PROD_FIRESTORE_PROJECT, database=operator_firestore_database(PROD_FIRESTORE_PROJECT)
        )
        ref = client.collection('listen_measurements').document('background_stt_custody')
        snapshot = ref.get(timeout=5, retry=None)
        if not snapshot.exists:
            # The veto commits in the same transaction as any late exposure, so a
            # successful read of no document means none has ever committed.
            return True
        late = (snapshot.to_dict() or {}).get('last_late_at')
        return isinstance(late, datetime) and late.utcoffset() is not None and late < start
    except Exception:
        # Keep provider exceptions, including resource paths, out of release logs.
        return False


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', required=True, help='ISO 8601 trial start with timezone')
    passed = check(parser.parse_args(argv).baseline)
    print('late-exposure check: PASS' if passed else 'late-exposure check: HOLD')
    return 0 if passed else 1


if __name__ == '__main__':
    raise SystemExit(main())
