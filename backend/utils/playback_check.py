"""Daily random check that finished recordings can be played in full. It reads and publishes counts, never writes."""

from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import logging
import random

from google.cloud.firestore_v1.base_query import FieldFilter
from prometheus_client import Gauge

from database import record_projection_rebuild as jobs
from utils.batch_pipeline.record_projection_rebuild import discover, missing_seconds

logger = logging.getLogger(__name__)
DRAWS = 200  # Random moments; each takes the next few recordings that finished.
ROWS_PER_DRAW = 6
WINDOW = timedelta(days=1)
SETTLE = timedelta(hours=2)
NO_PLAYER_SECONDS = 1.0
MISSING_SECONDS = 5.0
FIELDS = [
    'audio_files',
    'claims',
    'deleted',
    'discarded',
    'has_content',
    'private_cloud_sync_enabled',
    'recording',
    'sync_merged_into',
    'uses_custom_stt',
    'v3_audio_erased',
    'v3_derived',
    'v3_pending',
]
RESULTS = ('checked', 'no_player', 'missing_audio', 'card_without_player', 'words_without_audio', 'error')
CHECKED = Gauge('omi_playback_check_recordings', 'Finished recordings in the daily random check, by result', ['result'])


def _draw(client, moment, end, timeout):
    query = (
        client.collection_group('conversations')
        .where(filter=FieldFilter('status', '==', 'completed'))
        .where(filter=FieldFilter('finished_at', '>=', moment))
        .where(filter=FieldFilter('finished_at', '<', end))
        .order_by('finished_at')
        .order_by('__name__')
        .select(FIELDS)
        .limit(ROWS_PER_DRAW)
    )
    return list(query.stream(timeout=timeout, retry=None))


def _checkable(row):
    skip = (
        'deleted',
        'discarded',
        'sync_merged_into',
        'v3_audio_erased',
        'v3_derived',
        'v3_pending',
        'uses_custom_stt',
    )
    return row.get('private_cloud_sync_enabled') is not False and not any(row.get(key) for key in skip)


def _card_without_player(client, uid, cid, row, timeout):
    """A v3 recording plays through its cards: a finished one without a piece of it has no player for that part."""
    conversations = client.collection('users').document(uid).collection('conversations')
    claimed = {claim['conversation_id'] for claim in row.get('claims') or [] if claim.get('conversation_id')}
    fields = ['recording_pieces', 'deleted', 'discarded', 'v3_unlocked']
    for card in client.get_all(
        [conversations.document(card_id) for card_id in claimed], field_paths=fields, timeout=timeout, retry=None
    ):
        data = card.to_dict() or {}
        if not card.exists or data.get('deleted') or data.get('discarded') or data.get('v3_unlocked'):
            continue
        if not any(piece.get('recording_id') == cid for piece in data.get('recording_pieces') or []):
            return True
    return False


def _check(client, snapshot, budget):
    row = snapshot.to_dict() or {}
    uid, cid = snapshot.reference.parent.parent.id, snapshot.id
    try:
        budget.check()
        if not jobs.preflight_projection(uid, cid, firestore_client=client):
            return None  # Storage is off for the account, or a deletion or a privacy hold forbids listing.
        discovery = discover(uid, cid)
        if discovery is None:
            return None
        if not discovery[3]:
            return 'error'  # A part of the listing failed, so nothing says what is missing.
        saved, _, files, _ = discovery
        stored = [file.model_dump() for file in files]
        if not stored:
            return 'words_without_audio' if row.get('has_content') and not saved else 'complete'
        lost = missing_seconds(stored, saved)
        if not saved:
            return 'no_player' if lost > NO_PLAYER_SECONDS else 'complete'
        if lost > MISSING_SECONDS:
            return 'missing_audio'
        if row.get('recording') and _card_without_player(client, uid, cid, row, budget.timeout()):
            return 'card_without_player'  # Its own line: the repair fixes lists, and this has no baseline yet.
        return 'complete'
    except Exception as error:
        logger.warning('event=playback_check_error exception_type=%s', type(error).__name__)
        return 'error'


def run(*, client, budget, report, now=None, seed=None):
    now = now or datetime.now(timezone.utc)
    end, pick = now - SETTLE, random.Random(seed)
    moments = [end - WINDOW * pick.random() for _ in range(DRAWS)]
    counts = Counter()
    pool = ThreadPoolExecutor(16)
    try:
        drawn = {}
        for page in pool.map(lambda moment: _draw(client, moment, end, budget.timeout()), moments):
            drawn.update({snapshot.reference.path: snapshot for snapshot in page})
        rows = [snapshot for snapshot in drawn.values() if _checkable(snapshot.to_dict() or {})]
        for result in pool.map(lambda snapshot: _check(client, snapshot, budget), rows):
            if result is not None:
                counts[result] += 1
                counts['checked'] += result != 'error'
    finally:
        pool.shutdown(wait=False, cancel_futures=True)
    for result in RESULTS:
        CHECKED.labels(result=result).set(counts[result])
    report.update(outcome='ok', drawn=len(drawn), results={result: counts[result] for result in RESULTS})
