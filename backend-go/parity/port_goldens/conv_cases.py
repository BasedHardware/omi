"""Write the `conversations-read` cases: seeded states and the request shapes clients send (SCA-9191).

    cd backend && ../backend-go/scripts/with-firestore.sh env PYTHONPATH=../backend-go \\
        .venv/bin/python -m parity.port_goldens.conv_cases [--out DIR]

Every stored row is written through Python's own write encoder (`encode_conversation_for_write`,
and `transcript_multipart.prepare_write` for parts), never typed by hand, except the forms a
writer no longer produces (marked `legacy` below). Values are invented (`uid-test-conv-*`).

A case whose request needs another case's answer (a cursor page) is written only once that case
has been recorded: run this, record, run this again, record again (`conv_record.sh` does). A
recorded `then` is kept only while the case's `given` and `when` are unchanged.
"""

from __future__ import annotations

import argparse
import base64
import copy
import gzip
import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .app import BACKEND_DIR, E2E_DIR, TEST_ADMIN_KEY
from .conv_taps import value
from .snapshot import canonical, corpus_dir

UNIT = 'conversations-read'
UTC = timezone.utc
CLOCK = datetime(2026, 12, 8, 12, 0, 0, tzinfo=UTC)
CLOCK_TEXT = '2026-12-08T12:00:00Z'
BASE = datetime(2026, 12, 8, 10, 0, 0, 123456, tzinfo=UTC)
# The pinned base environment: the prod `backend` values that change these reads
# (backend/deploy/runtime_env/prod.overlay.yaml, read from Git, not from the cluster), except
# `conversation_list_bookmark`, 100 in prod and 0 here: the bookmark component (C8) and offset
# pages are cut from the Go port, so its page ones write no `clbm:` map, and the recorder's
# `redis_changed` cannot hold that map's zlib bytes.
PROD_LEVERS = (
    '{"action_items_page":100,"action_items_ttl120":100,"backfill_task_reads":100,"bpp_decision_cache":0,'
    '"bpp_generation_memo":100,"candidates_page":100,"canonical_statuses_dedupe":100,'
    '"conversation_list_bookmark":0,"conversation_list_bookmark_shadow":0,"conversation_list_cursor":100,'
    '"deletion_marker_cache":100,"finjob_candidate_queries":100,"historical_scan_memo":100,'
    '"ledger_purge_coalesce":100,"lifecycle_record_pending_head":100,"mcp_conversation_cards_cache":100,'
    '"memory_list_index_window":100,"people_scan_dedupe":100,"privacy_checks_shadow":0,"privacy_ttl60":0,'
    '"queue_age_sample_budget":100,"request_read_dedupe":100,"serving_config_cache":100,"singleton_loops":100,'
    '"subscription_cache":100,"sync_snapshot_resolve_cache":100,"usage_month_cache":100,"usage_month_total":100,'
    '"privacy_negative_lookup_cache":0,"batch_timeliness_leader":100,"bpp_owner_memo_enforce":100}'
)
BASE_ENV = {
    'FIRESTORE_READ_LEVERS': PROD_LEVERS,
    'CONVERSATIONS_V3': 'on',
    'CONVERSATIONS_V3_STAGE': 'all',
    'OMI_HOME_VISIBILITY_INDEX_STAGE': 'beta',
    'OMI_HOME_VISIBILITY_INDEX_AUDIT_PERCENT': '100',
    'OMI_HOME_VISIBILITY_INDEX_WRITERS_SERVING_AT': '2026-12-02T05:15:00Z',
    'CONVERSATIONS_V3_LIVE_RECAP_COHORT': '',
}

# The measured list shapes (KB apid-conversations-read-parity-2026-12-15.md section 1).
CAPTURE = [['include_discarded', 'false'], ['limit', '1'], ['offset', '0'], ['statuses', 'in_progress']]
HOME = [['include_discarded', 'false'], ['limit', '50'], ['offset', '0'], ['statuses', '']]
SCRIPTS = [['limit', '10'], ['statuses', 'completed']]


def _setup_python():
    for path in (str(BACKEND_DIR), str(E2E_DIR)):
        if path not in sys.path:
            sys.path.insert(0, path)
    import os

    from .app import freeze_clock

    os.chdir(BACKEND_DIR)
    # The write encoder stamps arrival_at from datetime.now: freeze it at the cases' given.clock
    # so a regenerated case has the same bytes. (It also reads the owner's user document, so
    # time.time stays real: gRPC deadlines run on it.)
    freeze_clock(CLOCK)
    # Encryption draws its nonces from os.urandom: a seeded stream instead, so a regenerated case
    # has the same ciphertext and its recorded `then` stays valid. Set before any backend import,
    # because transcript_multipart binds `urandom` at import.
    drawn = {'n': 0}

    def seeded_urandom(size: int) -> bytes:
        out = b''
        while len(out) < size:
            drawn['n'] += 1
            out += hashlib.sha256(f'conv-cases-urandom:{drawn["n"]}'.encode()).digest()
        return out[:size]

    os.urandom = seeded_urandom
    import conftest  # noqa: F401 - the e2e environment (ENCRYPTION_SECRET) the recorder also uses


def auth(uid: str) -> list:
    return [['Authorization', f'Bearer {TEST_ADMIN_KEY}{uid}']]


class Owner:
    """One synthetic owner: a user document, rows stored through the write encoder, side stores."""

    def __init__(self, uid: str, *, packed: bool = False):
        self.uid = uid
        self.packed = packed
        self.docs: dict[str, dict] = {f'users/{uid}': {'uid': uid, 'language': 'en', 'name': 'Fixture'}}
        self.redis: dict[str, str] = {}

    def put(self, path: str, fields: dict) -> None:
        self.docs[path] = fields

    def row(self, ident: str, at: datetime | None = None, *, level: str = 'standard', segments: int = 3, **over):
        from database.conversations import encode_conversation_for_write
        from models.conversation import Conversation, ConversationStatus, Structured
        from models.transcript_segment import TranscriptSegment
        from utils.conversations.projection_payload import omit_null_processing_state

        at = at or BASE
        texts = [
            TranscriptSegment(
                id=f'{ident}-s{n}',
                text=f'Synthetic line {n}.',
                speaker=f'SPEAKER_0{n % 2}',
                is_user=n % 2 == 0,
                start=n * 2.5,
                end=n * 2.5 + 2.0,
            ).model_dump(mode='json')
            for n in range(segments)
        ]
        model = Conversation(
            id=ident,
            created_at=at,
            started_at=at,
            finished_at=at + timedelta(seconds=7),
            structured=Structured(title=f'Synthetic {ident}', overview='Synthetic overview.'),
            language='en',
            transcript_segments=[],
            photos=[],
            status=ConversationStatus.completed,
        )
        payload = omit_null_processing_state(model.model_dump())
        payload['transcript_segments'] = texts
        payload.update(over)
        payload['data_protection_level'] = level
        stored = encode_conversation_for_write(self.uid, payload, level, allow_offload=False)
        # Every writer since the Home index fence stamps the visibility bit on a full replacement.
        from database import home_visibility_index

        home_visibility_index.stamp(stored)
        self.put(f'users/{self.uid}/conversations/{ident}', stored)
        return payload, stored

    def multipart(self, ident: str, at: datetime, *, level: str = 'standard', drop_part: bool = False):
        """A transcript in parts, as conversations_v3's batch commit writes one."""
        from database import transcript_multipart as tm

        payload, stored = self.row(ident, at, level=level, segments=tm._SEGMENTS_PER_PART + 4)
        row = dict(payload, **{tm.DOCUMENT_OVERFLOW: True})
        candidate = tm.prepare_write(self.uid, row, {}, stored)
        if candidate is None:
            raise SystemExit(f'conv_cases: {ident} did not partition')
        stored = dict(stored, transcript_segments=candidate['manifest'], transcript_parts_present=True)
        self.put(f'users/{self.uid}/conversations/{ident}', stored)
        for n, (key, blob) in enumerate(sorted(candidate['writes'].items())):
            if drop_part and n == 0:
                continue
            self.put(f'users/{self.uid}/conversations/{ident}/transcript_parts/{key}', {'blob': blob})

    def given(self, **extra) -> dict:
        documents = {path: {'fields': value(fields)['mapValue']['fields']} for path, fields in self.docs.items()}
        out = {
            'clock': CLOCK_TEXT,
            'id_seed': 1,
            'env': dict(BASE_ENV),
            'redis': dict(self.redis),
        }
        if self.packed:
            # Hundreds of rows: kept packed like then.taps (app.given_documents unpacks them).
            raw = json.dumps(documents, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
            out['firestore_packed'] = {
                'count': len(documents),
                'encoding': 'gzip+base64',
                'data': base64.b64encode(gzip.compress(raw, mtime=0)).decode('ascii'),
            }
        else:
            out['firestore'] = documents
        for key, item in extra.items():
            if key == 'env':
                out['env'].update(item)
            else:
                out[key] = item
        return out


def case(
    name: str,
    owner: Owner,
    query: list,
    *,
    path: str = '/v1/conversations',
    headers=None,
    rules=None,
    note: str = '',
    **given,
) -> dict:
    return {
        'schema': 'parity-case/v1',
        'unit': UNIT,
        'id': f'{UNIT}-{name}',
        'rules': rules or ['SCA-9191'],
        'note': note,
        # A row's `updated_at` is its Firestore update time, the store's own clock.
        'normalize': ['server-timestamp-in-window'],
        'given': owner.given(**given),
        'when': {
            'method': 'GET',
            'path': path,
            'query': query,
            'headers': auth(owner.uid) + (headers or []),
            'json': None,
        },
    }


def detail(name: str, owner: Owner, ident: str, query=None, **kw) -> dict:
    return case(name, owner, query or [], path=f'/v1/conversations/{ident}', **kw)


def capture_owners(*, certified: bool = False) -> list[dict]:
    """Slice 1's capture-poll owners (backend-go/scripts/parity/seed.py on lane/apid-conv-capture-poll).

    `certified` writes only the compact cases with the owner certified: written last, so their
    seeded nonces do not shift the bytes (and recordings) of every case after them.
    """
    from models.conversation import ConversationStatus

    live = dict(
        status=ConversationStatus.in_progress.value,
        private_cloud_sync_enabled=True,
        client_device_id='device-hash',
        client_platform='ios',
    )

    def batch_wait(hours):
        pending = CLOCK - timedelta(hours=hours, minutes=10)
        return dict(
            transcript_segments=[],
            record_lane_owner='batch_live_v1',
            has_content=False,
            home_transcription_pending_at=pending,
            home_transcription_deadline_at=pending + timedelta(hours=2),
        )

    older = BASE - timedelta(hours=1)
    owners = {
        'none': [('done', dict(status='completed'), None)],
        'one': [('live', {}, None)],
        'tie': [('a-live', {}, None), ('b-live', {}, None), ('older', {}, older)],
        'enhanced': [('live', {}, None)],
        'empty': [('live', dict(transcript_segments=[]), None)],
        'recording': [('live', dict(recording=True), None)],
        'locked': [('live', dict(is_locked=True), None)],
        'derived': [('live', dict(v3_derived=True), None), ('older', {}, older)],
        'duplicate': [('live', dict(dream_duplicate_of='other'), None)],
        'deleted': [('live', dict(deleted=True), None), ('older', {}, older)],
        'bridge': [('live', dict(sync_bridge_pending={'expires_at': 4102444800.0}), None)],
        'discarded': [('live', dict(discarded=True), None)],
        'deleting': [('live', {}, None)],
        'batch-live': [('live', batch_wait(0), None)],
        'batch-stale': [('live', batch_wait(3), None)],
    }
    cases = []
    for name, rows in ({} if certified else owners).items():
        owner = Owner(f'uid-test-conv-capture-{name}')
        level = 'enhanced' if name == 'enhanced' else 'standard'
        for ident, over, at in rows:
            owner.row(ident, at, level=level, **{**live, **over})
        if name == 'deleting':
            owner.put(f'account_deletions/{owner.uid}', {'wipe_status': 'pending'})
        cases.append(case(f'capture-{name}', owner, CAPTURE, headers=[['X-Omi-Home-Ownership', '1']]))
    # The app's poll with the compact capability under indexed list reads (SCA-7207 step 2a). With
    # the owner certified (2b: OMI_HOME_LIST_TRANSCRIPT_V1_CERTIFIED_OWNERS holds its digest) Python
    # reads field-masked rows; in_progress rows carry no list evidence, so it re-reads them in full,
    # charging the budget one more document per row, for the same body.
    tag = '-certified' if certified else ''
    for name in ('none', 'one', 'empty', 'locked', 'unloaded'):
        owner = Owner(f'uid-test-conv-capture-compact{tag}-{name}')
        for ident, over, at in owners.get(name, owners['one']):
            _, stored = owner.row(ident, at, **{**live, **over})
            if name == 'unloaded':  # a legacy row stored without a transcript
                drop = ('transcript_segments', 'transcript_segments_compressed')
                owner.put(
                    f'users/{owner.uid}/conversations/{ident}', {k: v for k, v in stored.items() if k not in drop}
                )
        headers = [['X-Omi-Home-Ownership', '1'], ['X-Omi-Home-List-Transcript', '1']]
        compact = {'OMI_INDEXED_LIST_READS_ENABLED': 'true'}
        if certified:
            compact['OMI_HOME_LIST_TRANSCRIPT_V1_CERTIFIED_OWNERS'] = hashlib.sha256(owner.uid.encode()).hexdigest()
        cases.append(case(f'capture-compact{tag}-{name}', owner, CAPTURE, headers=headers, env=compact))
    return cases


def form_owner() -> Owner:
    """One row in each stored transcript form, newest first in this order."""
    owner = Owner('uid-test-conv-forms')
    at = lambda n: BASE - timedelta(minutes=n)  # noqa: E731
    owner.row('f-compressed', at(1))
    owner.row('f-enhanced', at(2), level='enhanced')
    payload, _ = owner.row('f-inline', at(3))
    # legacy: a plain segment list with no compression flag, the form before compression.
    legacy = copy.deepcopy(owner.docs[f'users/{owner.uid}/conversations/f-inline'])
    legacy['transcript_segments'] = payload['transcript_segments']
    legacy['transcript_segments_compressed'] = False
    owner.put(f'users/{owner.uid}/conversations/f-inline', legacy)
    owner.multipart('f-multipart', at(4))
    owner.multipart('f-multipart-enhanced', at(5), level='enhanced')
    owner.row('f-corrupt-enhanced', at(7), level='enhanced')
    owner.docs[f'users/{owner.uid}/conversations/f-corrupt-enhanced']['transcript_segments'] = 'not-a-ciphertext'
    owner.row('f-corrupt-compressed', at(8))
    owner.docs[f'users/{owner.uid}/conversations/f-corrupt-compressed']['transcript_segments'] = b'not zlib'
    owner.row('f-sync-bridge', at(9), sync_bridge_pending={'expires_at': 4102444800.0})
    owner.row('f-user-title', at(10), user_title='Owner title')
    return owner


FORMS = [
    'f-compressed',
    'f-enhanced',
    'f-inline',
    'f-multipart',
    'f-multipart-enhanced',
    'f-corrupt-enhanced',
    'f-corrupt-compressed',
    'f-sync-bridge',
    'f-user-title',
]


def form_cases() -> list[dict]:
    owner = form_owner()
    cases = [
        case('scripts-forms', owner, SCRIPTS, note='every stored form on one page (limit,statuses: scripts)'),
        case(
            'home-forms-legacy',
            owner,
            HOME,
            headers=[['X-Omi-Home-Page-Mode', 'auto']],
            note='Home page one, owner not v3: legacy',
        ),
        case(
            'archive-forms',
            owner,
            [['include_discarded', 'true'], ['limit', '50'], ['offset', '0'], ['statuses', 'processing,completed']],
        ),
    ]
    for ident in FORMS:
        cases.append(detail(f'detail-poll-{ident}', owner, ident, [['status_poll', '1']]))
    return cases


def part_absent_cases() -> list[dict]:
    """A multipart transcript one of whose parts is missing: Python fails the whole read."""
    owner = Owner('uid-test-conv-part-absent')
    owner.row('p-ok', BASE)
    owner.multipart('p-part-absent', BASE - timedelta(minutes=1), drop_part=True)
    return [
        case('scripts-part-absent', owner, SCRIPTS, note='a missing transcript part on a listed row'),
        detail('detail-poll-part-absent', owner, 'p-part-absent', [['status_poll', '1']]),
    ]


def facts_cases() -> list[dict]:
    """Rows whose preparation reads per-owner facts (C3): a time zone, voice authority, corrections."""
    cases = []
    echo = {'title': 'Synthetic line 0.', 'overview': '', 'emoji': '🧠', 'category': 'other'}
    for name, zone in (('facts-zone', 'America/New_York'), ('facts-no-zone', None)):
        owner = Owner(f'uid-test-conv-{name}')
        if zone:
            owner.docs[f'users/{owner.uid}']['time_zone'] = zone
        owner.row('m-minimum', BASE, structured=echo)
        payload, _ = owner.row('m-voice', BASE - timedelta(minutes=1))
        voiced = copy.deepcopy(payload['transcript_segments'])
        voiced[0]['recurring_voice_id'] = 'rv-synthetic'
        owner.row('m-voice', BASE - timedelta(minutes=1), transcript_segments=voiced)
        owner.row('m-corrected', BASE - timedelta(minutes=2), has_transcript_corrections=True)
        cases.append(case(f'scripts-{name}', owner, SCRIPTS, note='rows that read owner facts while prepared'))
        cases.append(detail(f'detail-poll-{name}-minimum', owner, 'm-minimum', [['status_poll', '1']]))
    return cases


def tie_owner() -> Owner:
    """Five rows, three sharing one created_at: a limit-2 page boundary falls inside the tie."""
    owner = Owner('uid-test-conv-tie')
    owner.row('t1', BASE)
    for ident in ('t2', 't3', 't4'):
        owner.row(ident, BASE - timedelta(minutes=5))
    owner.row('t5', BASE - timedelta(minutes=10))
    return owner


def tie_cases(recorded: dict) -> list[dict]:
    owner = tie_owner()
    page = [['include_discarded', 'false'], ['limit', '2'], ['offset', '0'], ['statuses', '']]
    cursor_only = [['limit', '2'], ['statuses', 'completed']]
    cases = [
        case('tie-home-page1', owner, page, note='sort-key tie across a page boundary, page one'),
        case('tie-scripts-page1', owner, cursor_only, note='scripts cursor shape, page one'),
    ]
    for first, query, prefix in (
        ('tie-home-page1', page, 'tie-home'),
        ('tie-scripts-page1', cursor_only, 'tie-scripts'),
    ):
        for n in (2, 3):
            previous = recorded.get(f'{UNIT}-{first if n == 2 else f"{prefix}-page{n - 1}"}')
            token = ((previous or {}).get('then') or {}).get('headers', {}).get('x-omi-next-cursor')
            if not token:
                continue
            cases.append(
                case(
                    f'{prefix}-page{n}',
                    owner,
                    query + [['cursor', token]],
                    note=f'page {n} by the Python-minted cursor of page {n - 1}',
                )
            )
    cases.append(
        case(
            'cursor-tampered',
            owner,
            cursor_only + [['cursor', 'v1.tampered.token']],
            note='an unknown or stale cursor falls back to offset',
        )
    )
    return cases


def home_owner(uid: str, *, capable=True, beta=True, cutoff: datetime | None = None) -> Owner:
    owner = Owner(uid)
    if capable:
        owner.redis[f'conversations_v3:client_capable:{uid}'] = '1'
    if beta:
        owner.redis[f'episodes:client_seen:{uid}'] = '1'
    if cutoff is not None:
        owner.put(f'users/{uid}/home_list_index/cutoff', {'cutoff': cutoff, 'certified_at': cutoff, 'version': 1})
    # Recent rows (above the cutoff), one v3-derived card, one hidden from Home, one older row.
    owner.row('h-recent', BASE, v3_derived=True)
    owner.row('h-hidden', BASE - timedelta(minutes=1), home_hidden=True, v3_derived=True)
    owner.row('h-legacy-piece', BASE - timedelta(minutes=2))
    owner.row('h-old', BASE - timedelta(days=3))
    return owner


def home_cases() -> list[dict]:
    cutoff = BASE - timedelta(days=1)
    indexed = home_owner('uid-test-conv-home-indexed', cutoff=cutoff)
    unfenced = home_owner('uid-test-conv-home-unfenced', cutoff=None)
    absent = home_owner('uid-test-conv-home-cutoff-absent', cutoff=None)
    v3_off = home_owner('uid-test-conv-home-v3-off', capable=False, beta=False, cutoff=cutoff)
    mode = lambda m: [['X-Omi-Home-Page-Mode', m]] if m else []  # noqa: E731
    continuation = [['include_discarded', 'false'], ['limit', '50'], ['offset', '2'], ['statuses', '']]
    return [
        case('home-indexed-auto', indexed, HOME, headers=mode('auto')),
        case('home-indexed-indexed', indexed, HOME, headers=mode('indexed')),
        case('home-indexed-legacy', indexed, HOME, headers=mode('legacy')),
        case('home-indexed-absent', indexed, HOME, note='no mode header: an older app'),
        case(
            'home-indexed-auto-offset',
            indexed,
            continuation,
            headers=mode('auto'),
            note='an auto continuation restarts at page one, legacy',
        ),
        case(
            'home-indexed-indexed-offset',
            indexed,
            continuation,
            headers=mode('indexed'),
            note='a cursorless indexed continuation restarts at page one, legacy',
        ),
        case(
            'home-indexed-drill-in',
            indexed,
            HOME + [['start_date', '2026-12-08T00:00:00Z']],
            headers=mode('auto'),
            note='Home day drill-in: not default Home',
        ),
        case(
            'home-unfenced-indexed',
            unfenced,
            HOME,
            headers=mode('indexed'),
            env={'OMI_HOME_VISIBILITY_INDEX_WRITERS_SERVING_AT': ''},
            note='no writer fence: no cutoff, so Python answers legacy (the answer Go gives with no stored cutoff)',
        ),
        case(
            'home-cutoff-absent-auto',
            absent,
            HOME,
            headers=mode('auto'),
            note='derived: Python certifies and creates the cutoff (a write); Go answers legacy, as in home-unfenced-indexed',
        ),
        case('home-v3-off-auto', v3_off, HOME, headers=mode('auto')),
        case('home-v3-killed', indexed, HOME, headers=mode('auto'), env={'CONVERSATIONS_V3': 'off'}),
        case(
            'home-index-killed',
            indexed,
            HOME,
            headers=mode('indexed'),
            env={'OMI_HOME_VISIBILITY_INDEX_ENABLED': 'false'},
        ),
        case(
            'dated-range',
            indexed,
            HOME + [['start_date', '2026-12-05T00:00:00Z'], ['end_date', '2026-12-08T23:59:59Z']],
        ),
        case(
            'dated-range-naive',
            indexed,
            HOME + [['start_date', '2026-12-05T00:00:00'], ['end_date', '2026-12-08T23:59:59']],
        ),
        case(
            'dated-range-inverted',
            indexed,
            HOME + [['start_date', '2026-12-09T00:00:00Z'], ['end_date', '2026-12-08T00:00:00Z']],
        ),
    ]


def hold_owner(uid: str, *, v3: bool) -> Owner:
    """Completed batch captures waiting for their transcript (home_titles.applies), each with
    a different wait clock, so `deadline` runs on every branch it has."""
    owner = Owner(uid)
    if v3:
        owner.redis[f'conversations_v3:client_capable:{uid}'] = '1'
        owner.redis[f'episodes:client_seen:{uid}'] = '1'
        cutoff = BASE - timedelta(days=3)
        owner.put(f'users/{uid}/home_list_index/cutoff', {'cutoff': cutoff, 'certified_at': cutoff, 'version': 1})
    untitled = {'title': '', 'overview': '', 'emoji': '🧠', 'category': 'other'}
    waiting = dict(status='completed', record_lane_owner='batch_live_v1', transcript_segments=[], structured=untitled)

    def pending(hours: float) -> dict:
        at = CLOCK - timedelta(hours=hours)
        return dict(home_transcription_pending_at=at, home_transcription_deadline_at=at + timedelta(hours=2))

    rows = [
        # inside the 24 h bound: Transcribing
        ('hd-fresh', pending(0.2)),
        # past the bound from its pending stamp
        ('hd-overdue', pending(25)),
        # a later first admission moves the anchor
        ('hd-admitted', {**pending(25), 'record_admitted_at': (CLOCK - timedelta(hours=1)).timestamp()}),
        # only the episode deadline: the seal-wait branch
        ('hd-episode', {'episode_transcription_deadline_at': CLOCK - timedelta(hours=1)}),
        # no pending stamp: the wait starts at the deadline minus its interval
        ('hd-deadline-only', {'home_transcription_deadline_at': CLOCK - timedelta(hours=30)}),
    ]
    for n, (ident, stamps) in enumerate(rows):
        owner.row(ident, BASE - timedelta(minutes=n), **{**waiting, **stamps})
    return owner


def hold_cases() -> list[dict]:
    legacy = hold_owner('uid-test-conv-hold', v3=False)
    v3 = hold_owner('uid-test-conv-hold-v3', v3=True)
    poll = [['status_poll', '1']]
    return [
        case(
            'home-hold-legacy',
            legacy,
            HOME,
            headers=[['X-Omi-Home-Page-Mode', 'legacy']],
            note='batch captures waiting for a transcript, one per wait clock',
        ),
        case(
            'home-hold-v3-auto',
            v3,
            HOME,
            headers=[['X-Omi-Home-Page-Mode', 'auto']],
            note='the same rows on an indexed v3 Home',
        ),
        case('scripts-hold', legacy, SCRIPTS),
        detail('detail-poll-hold-fresh', legacy, 'hd-fresh', poll),
        detail('detail-poll-hold-overdue', legacy, 'hd-overdue', poll),
    ]


HIDDEN_RUN = 600


def hidden_run_cases(recorded: dict) -> list[dict]:
    """600 hidden rows newest (above the 512 hidden-row cap) over three visible rows: page one stops
    at the cap, and the Python-minted cursor continues past the run."""
    owner = Owner('uid-test-conv-hidden-run', packed=True)
    for n in range(1, 4):
        owner.row(f'v{n}', BASE - timedelta(days=2, minutes=n), segments=0)
    for n in range(HIDDEN_RUN):
        owner.row(f'h{n:03d}', BASE - timedelta(seconds=n), segments=0, home_hidden=True)
    page = [['include_discarded', 'false'], ['limit', '50'], ['offset', '0'], ['statuses', '']]
    headers = [['X-Omi-Home-Page-Mode', 'legacy']]
    cases = [case('hidden-run-page1', owner, page, headers=headers, note='a hidden run longer than the 512-row cap')]
    previous = recorded.get(f'{UNIT}-hidden-run-page1') or {}
    token = (previous.get('then') or {}).get('headers', {}).get('x-omi-next-cursor')
    if token:
        cases.append(
            case(
                'hidden-run-page2',
                owner,
                page + [['cursor', token]],
                headers=headers,
                note='the continuation on the cursor page one minted inside the run',
            )
        )
    return cases


def budget_owner() -> Owner:
    """Twelve plain rows, then a multipart row (two parts) and three more plain rows."""
    owner = Owner('uid-test-conv-budget')
    for n in range(12):
        owner.row(f'b{n:02d}', BASE - timedelta(minutes=n))
    return owner


def budget_cases(recorded: dict) -> list[dict]:
    """Request budgets cut mid-page: the document limit on plain rows (and the page after it, on the
    cursor Python returns), the limit inside a multipart row's parts, and a zero read budget."""
    plain = budget_owner()
    parts = Owner('uid-test-conv-budget-parts')
    for n in range(3):
        parts.row(f'p{n}', BASE - timedelta(minutes=n))
    parts.multipart('p-multipart', BASE - timedelta(minutes=3))
    for n in range(4, 7):
        parts.row(f'p{n}', BASE - timedelta(minutes=n))
    legacy = [['X-Omi-Home-Page-Mode', 'legacy']]
    docs = lambda n: {'OMI_LIST_READ_MAX_DOCUMENTS': str(n)}  # noqa: E731
    cases = [
        case(
            'budget-docs-home-page1',
            plain,
            HOME,
            headers=legacy,
            env=docs(5),
            note='the document limit runs out mid-page on plain rows',
        ),
        case(
            'budget-docs-scripts-parts-last',
            parts,
            SCRIPTS,
            env=docs(5),
            note='the part loader takes the last document; the next row cuts the page',
        ),
        case(
            'budget-docs-scripts-parts-loader',
            parts,
            SCRIPTS,
            env=docs(4),
            note="the part loader's reservation exceeds the documents left",
        ),
        case(
            'budget-deadline-zero',
            plain,
            HOME,
            headers=legacy,
            env={'OMI_LIST_READ_BUDGET_SECONDS': '0'},
            note='a zero read budget: the deadline refuses the first read',
        ),
    ]
    previous = recorded.get(f'{UNIT}-budget-docs-home-page1') or {}
    token = (previous.get('then') or {}).get('headers', {}).get('x-omi-next-cursor')
    if token:
        cases.append(
            case(
                'budget-docs-home-page2',
                plain,
                HOME + [['cursor', token]],
                headers=legacy,
                env=docs(5),
                note='the page after a truncated page, on the cursor Python returned',
            )
        )
    return cases


def sidecar_owner() -> Owner:
    """Speaker-grouping sidecars as the write encoder seals them (protect_segments)."""
    import zlib

    owner = Owner('uid-test-conv-sidecar')
    later = (CLOCK + timedelta(days=7)).timestamp()
    earlier = (CLOCK - timedelta(hours=1)).timestamp()

    def segment(ident: str, n: int, **grouping) -> dict:
        return dict(
            id=ident,
            text=f'Synthetic line {n}.',
            speaker=f'SPEAKER_0{n % 2}',
            speaker_id=n % 2,
            is_user=n % 2 == 0,
            start=n * 2.5,
            end=n * 2.5 + 2.0,
            **grouping,
        )

    def provider(n: int) -> dict:
        return {'id': n % 2, 'scope': 'provider', 'provider': 'deepgram'}

    segments = [
        # accepted: provider speaker and a live shadow
        segment(
            'sc-s0',
            0,
            provider_speaker=provider(0),
            speaker_grouping_shadow={'v1': 'same'},
            speaker_grouping_shadow_expires_at=later,
        ),
        # accepted, but the shadow is past its expiry: only provider_speaker is restored
        segment(
            'sc-s1',
            1,
            provider_speaker=provider(1),
            speaker_grouping_shadow={'v1': 'split'},
            speaker_grouping_shadow_expires_at=earlier,
        ),
        segment('sc-s2', 2),
    ]
    owner.row('sc-sealed', BASE, transcript_segments=segments)
    # A rejected record: the same sealed sidecars, swapped between their segments (a binding failure).
    owner.row('sc-swapped', BASE - timedelta(minutes=1), transcript_segments=copy.deepcopy(segments))
    path = f'users/{owner.uid}/conversations/sc-swapped'
    stored = owner.docs[path]
    raw = json.loads(zlib.decompress(stored['transcript_segments']))
    raw[0]['speaker_grouping_internal'], raw[1]['speaker_grouping_internal'] = (
        raw[1]['speaker_grouping_internal'],
        raw[0]['speaker_grouping_internal'],
    )
    owner.docs[path] = dict(stored, transcript_segments=zlib.compress(json.dumps(raw).encode('utf-8')))
    return owner


def sidecar_cases() -> list[dict]:
    owner = sidecar_owner()
    return [
        case('scripts-sidecar', owner, SCRIPTS, note='speaker-grouping sidecars: sealed, expired shadow, swapped'),
        detail('detail-sidecar-sealed', owner, 'sc-sealed'),
        detail('detail-sidecar-swapped', owner, 'sc-swapped'),
    ]


def _segments(ids: list[str]) -> list[dict]:
    return [
        dict(
            id=ident,
            text=f'Synthetic line {n}.',
            speaker=f'SPEAKER_0{n % 2}',
            speaker_id=n % 2,
            is_user=n % 2 == 0,
            start=n * 2.5,
            end=n * 2.5 + 2.0,
        )
        for n, ident in enumerate(ids)
    ]


SEGMENT_UUIDS = ['11111111-1111-4111-8111-111111111111', '22222222-2222-4222-9222-222222222222']
UNKNOWN_UUID = '33333333-3333-4333-a333-333333333333'


def detail_paths_owner() -> Owner:
    """Rows whose detail (and list) presentation changes them: citation repair, legacy recap
    redaction, the live preview, the historical projection and photos."""
    from utils.conversations.render import render_sections_markdown

    owner = Owner('uid-test-conv-detail-paths')
    at = lambda n: BASE - timedelta(minutes=n)  # noqa: E731
    # 1. v3 notes whose stored body still carries UUID citation units: one known segment id
    # (recovered into source_segment_ids) and one unknown (removed).
    sections = [
        {
            'heading': 'Decisions',
            'body_markdown': f'We agreed to ship on Friday ({SEGMENT_UUIDS[0]}). '
            f'Review moves to Monday ({SEGMENT_UUIDS[1]}, {UNKNOWN_UUID}).',
            'source_segment_ids': [],
        }
    ]
    owner.row(
        'dp-citations',
        at(1),
        v3_derived=True,
        v3_notes_written=True,
        transcript_segments=_segments(SEGMENT_UUIDS),
        structured={
            'title': 'Planning',
            'overview': render_sections_markdown(sections),
            'emoji': '🗓️',
            'category': 'work',
            'sections': sections,
        },
    )
    # 2. A legacy live recap written on open while the window was still open.
    recap = [{'heading': 'So far', 'body_markdown': 'Talking through the plan.', 'source_segment_ids': []}]
    owner.row(
        'dp-legacy-recap',
        at(2),
        v3_derived=True,
        status='in_progress',
        private_cloud_sync_enabled=True,
        summary_covers_through=at(2) + timedelta(seconds=5),
        structured={
            'title': 'Live',
            'overview': 'Owner overview.',
            'emoji': '🧠',
            'category': 'other',
            'sections': recap,
            'note_claims': [{'id': 'c1', 'text': 'Talking through the plan.'}],
        },
    )
    # 4. A historical-tier row with no summary yet: summary_on_open.
    owner.row(
        'dp-historical',
        at(4),
        processing_tier='historical',
        structured={'title': '', 'overview': '', 'emoji': '🧠', 'category': 'other'},
    )
    # 5. Two photos on one row, through Python's photo write codec.
    owner.row('dp-photos', at(5), has_photos=True)
    photo_owner_rows(owner, 'dp-photos', at(5), 2)
    return owner


def photo_owner_rows(owner: Owner, ident: str, at: datetime, count: int) -> None:
    from database.conversations import prepare_photo_for_write
    from models.conversation import ConversationPhoto

    for n in range(count):
        pid = f'{ident}-p{n}'
        photo = ConversationPhoto(id=pid, base64='aGVsbG8=', description=f'Synthetic photo {n}', created_at=at)
        stored = prepare_photo_for_write({**photo.model_dump(), 'id': pid}, owner.uid, 'standard')
        owner.put(f'users/{owner.uid}/conversations/{ident}/photos/{pid}', stored)


def live_preview_owner() -> Owner:
    """3. A v3 row in progress with a live summary receipt as the v3 summary writer stores it."""
    from database import conversations_v3_processing as v3p
    from utils import encryption

    owner = Owner('uid-test-conv-live-preview')
    payload, stored = owner.row(
        'lp-live',
        BASE,
        v3_derived=True,
        status='in_progress',
        private_cloud_sync_enabled=True,
        transcript_segments=_segments(['lp-s0', 'lp-s1', 'lp-s2']),
    )
    covers = payload['finished_at']
    preview = {'title': 'Live preview', 'overview': 'What has been said so far.', 'emoji': '🧠', 'category': 'other'}
    receipt = {
        'input': v3p._live_summary_fingerprint(payload),
        'coverage': covers,
        'segments': len(payload['transcript_segments']),
        'ciphertext': encryption.encrypt(json.dumps(preview, default=str), owner.uid),
    }
    owner.put(f'users/{owner.uid}/conversations/lp-live', dict(stored, v3_live_summary=receipt))
    return owner


def raise_owner(uid: str, at: datetime, **over) -> Owner:
    """6. A completed row with a dict where Python tests set membership: the request raises."""
    owner = Owner(uid)
    owner.row('rv-ok', at + timedelta(minutes=1))
    owner.row('rv-dict', at, **over)
    return owner


def admission_owner() -> Owner:
    """7. Batch captures waiting for a transcript, with current jobs in the dev stage's batch store
    (the loopback emulator): one ready (processing), one allowance-held."""
    owner = Owner('uid-test-conv-admission')
    pending = CLOCK - timedelta(minutes=12)
    waiting = dict(
        status='completed',
        record_lane_owner='batch_live_v1',
        transcript_segments=[],
        structured={'title': '', 'overview': '', 'emoji': '🧠', 'category': 'other'},
        home_transcription_pending_at=pending,
        home_transcription_deadline_at=pending + timedelta(hours=2),
    )
    owner.row('ad-processing', BASE, **waiting)
    owner.row('ad-held', BASE - timedelta(minutes=1), **waiting)
    jobs = 'batch_pipeline_dev_jobs'
    owner.put(
        f'{jobs}/job-processing',
        {
            'owner_id': owner.uid,
            'conversation_id': 'ad-processing',
            'state': 'ready',
            'available_at': (CLOCK - timedelta(minutes=5)).timestamp(),
        },
    )
    owner.put(
        f'{jobs}/job-held',
        {
            'owner_id': owner.uid,
            'conversation_id': 'ad-held',
            'state': 'allowance_held',
            'compute_decision': {'outcome': 'held', 'reason': 'allowance_exhausted'},
        },
    )
    return owner


def detail_path_cases() -> list[dict]:
    paths = detail_paths_owner()
    preview = live_preview_owner()
    lane = {'record_lane_owner': {'lane': 'batch_live_v1'}}
    provenance = {
        'structured': {
            'title': 'Held',
            'overview': 'x',
            'emoji': '🧠',
            'category': 'other',
            'title_provenance': {'k': 'v'},
        }
    }
    # Finished within the 2 h settling hold, the hold's own membership tests raise (rowvisible);
    # finished before it, the batch-admission match raises later (homeproject read_admissions).
    settling = CLOCK - timedelta(minutes=30)
    raise_settling_lane = raise_owner('uid-test-conv-raise-settling', settling, **lane)
    raise_settling_provenance = raise_owner('uid-test-conv-raise-provenance', settling, **provenance)
    raise_admission = raise_owner('uid-test-conv-raise', BASE - timedelta(minutes=1), **lane)
    admitted = admission_owner()
    recap = {'CONVERSATIONS_V3_LIVE_RECAP_COHORT': f'uid:{preview.uid}'}
    dev = {'OMI_ENV_STAGE': 'dev'}
    legacy = [['X-Omi-Home-Page-Mode', 'legacy']]
    cases = [
        detail('detail-citation-repair', paths, 'dp-citations', note='1: UUID citation units in stored v3 notes'),
        detail('detail-legacy-recap', paths, 'dp-legacy-recap', note='2: a legacy live recap, redacted'),
        case(
            'inprogress-legacy-recap',
            paths,
            [['limit', '10'], ['statuses', 'in_progress,processing']],
            note='2: the same row on a list; statuses=in_progress alone is capture_only and hides v3 rows',
        ),
        detail('detail-live-preview', preview, 'lp-live', env=recap, note='3: read_live_summary returns a preview'),
        detail('detail-historical', paths, 'dp-historical', note='4: summary_on_open'),
        detail('detail-photos-two', paths, 'dp-photos', note='5: two photos'),
        case(
            'home-detail-paths',
            paths,
            HOME,
            headers=legacy,
            note='1, 4, 5: the same rows on the Home list (photos row, historical row)',
        ),
        case('scripts-raise-settling-lane', raise_settling_lane, SCRIPTS, note='6: dict record_lane_owner in the hold'),
        case(
            'scripts-raise-settling-provenance',
            raise_settling_provenance,
            SCRIPTS,
            note='6: dict title_provenance in the hold',
        ),
        case('scripts-raise-admission-lane', raise_admission, SCRIPTS, note='6: dict record_lane_owner, past the hold'),
        case(
            'home-admissions-dev',
            admitted,
            HOME,
            headers=legacy,
            env=dev,
            note='7: processing and allowance_held admissions',
        ),
        detail('detail-admission-processing', admitted, 'ad-processing', env=dev),
        detail('detail-admission-held', admitted, 'ad-held', env=dev),
    ]
    return cases + [poll_variant(item) for item in cases if item['id'] in POLLED]


# The detail cases above, again as the macOS status poll sends them (status_poll=1): the shape I2 serves.
POLLED = {
    f'{UNIT}-{name}'
    for name in (
        'detail-admission-held',
        'detail-admission-processing',
        'detail-citation-repair',
        'detail-historical',
        'detail-legacy-recap',
        'detail-live-preview',
        'detail-photos-two',
    )
}


def poll_variant(item: dict) -> dict:
    polled = copy.deepcopy(item)
    polled['id'] = f"{item['id']}-poll"
    polled['note'] = (item.get('note') + '; ' if item.get('note') else '') + 'with status_poll=1'
    polled['when']['query'] = item['when']['query'] + [['status_poll', '1']]
    return polled


def open_variant(item: dict) -> dict:
    """A recorded status poll again without status_poll: the plain detail read slice A serves."""
    opened = copy.deepcopy(item)
    opened['id'] = item['id'].replace(f'{UNIT}-detail-poll-', f'{UNIT}-detail-open-', 1)
    opened['note'] = (item.get('note') + '; ' if item.get('note') else '') + 'without status_poll'
    opened['when']['query'] = [pair for pair in item['when']['query'] if pair[0] != 'status_poll']
    return opened


def replant_part(owner: Owner, ident: str, index: int, encode) -> None:
    """Re-seal part `index` of a multipart row with Python's own part codec (_seal_part, part_id), its
    JSON re-encoded by `encode`. The write encoder only writes ASCII JSON, so a part in another
    encoding can only be planted: the case is tampered, as the corrupt-form rows are."""
    import zlib

    from database import transcript_multipart as tm
    from utils.encryption import derive_key

    path = f'users/{owner.uid}/conversations/{ident}'
    stored = copy.deepcopy(owner.docs[path])
    manifest = stored['transcript_segments']
    key = manifest['parts'][index]
    blob = owner.docs[f'{path}/transcript_parts/{key}']['blob']
    segments = json.loads(zlib.decompress(tm._open_part(owner.uid, ident, blob)))
    encoded = encode(segments)
    sealed = tm._seal_part(derive_key(owner.uid), tm._body_aad(owner.uid, ident), encoded)
    new_key = tm.part_id(sealed)
    del owner.docs[f'{path}/transcript_parts/{key}']
    owner.put(f'{path}/transcript_parts/{new_key}', {'blob': sealed})
    manifest['parts'][index] = new_key
    manifest['decoded_sizes'][index] = len(encoded)
    owner.put(path, stored)


def utf16(segments) -> bytes:
    return json.dumps(segments).encode('utf-16')  # with its byte-order mark, as Python writes utf-16


def utf8_bom(segments) -> bytes:
    return b'\xef\xbb\xbf' + json.dumps(segments).encode('utf-8')


def unprovable_owners() -> tuple[Owner, Owner]:
    """Multipart rows whose first part is valid JSON Python loads from non-UTF-8 bytes."""
    plain = Owner('uid-test-conv-unprovable')
    plain.multipart('u-utf16', BASE)
    replant_part(plain, 'u-utf16', 0, utf16)
    plain.multipart('u-bom', BASE - timedelta(minutes=1))
    replant_part(plain, 'u-bom', 0, utf8_bom)
    failing = Owner('uid-test-conv-unprovable-then-fail')
    failing.multipart('u-utf16-bad-tail', BASE)
    replant_part(failing, 'u-utf16-bad-tail', 0, utf16)
    path = f'users/{failing.uid}/conversations/u-utf16-bad-tail'
    # The inline tail no longer opens: AES-GCM authentication fails on these bytes.
    failing.docs[path]['transcript_segments']['tail'] = b'\x00' * 64
    return plain, failing


def unprovable_cases() -> list[dict]:
    plain, failing = unprovable_owners()
    poll = [['status_poll', '1']]
    return [
        case('scripts-unprovable', plain, SCRIPTS, note='multipart parts in UTF-16 and UTF-8 with a BOM (tampered)'),
        detail('detail-poll-unprovable-utf16', plain, 'u-utf16', poll),
        detail('detail-poll-unprovable-bom', plain, 'u-bom', poll),
        case('scripts-unprovable-then-fail', failing, SCRIPTS, note='a UTF-16 part, then a tail that fails (tampered)'),
        detail('detail-poll-unprovable-then-fail', failing, 'u-utf16-bad-tail', poll),
    ]


def voice_owner() -> Owner:
    """Recurring-voice profiles sealed with recurring_voices.seal, indexed by pool_token, as
    write_profiles stores them: rv-recurring is suggestable; rv-candidate (one source) is not."""
    from database import recurring_voices
    from utils.speakers import auto_enroll as pools

    owner = Owner('uid-test-conv-voices')
    dim = pools.DIM
    axis = lambda n: [1.0 if i == n else 0.0 for i in range(dim)]  # noqa: E731
    at = (CLOCK - timedelta(days=1)).timestamp()
    profiles = {
        'rv-recurring': {
            'state': 'recurring',
            'entries': [
                {'vector': axis(0), 'conversation_id': 'src-1', 'at': at},
                {'vector': axis(0), 'conversation_id': 'src-2', 'at': at},
            ],
        },
        'rv-candidate': {
            'state': 'candidate',
            'entries': [{'vector': axis(2), 'conversation_id': 'src-3', 'at': at}],
        },
    }
    index = {}
    for vid, profile in profiles.items():
        blob = recurring_voices.seal(owner.uid, vid, profile)
        owner.put(
            f'users/{owner.uid}/{recurring_voices.COLLECTION}/{vid}',
            {'sealed': blob, 'expires_at': datetime.fromtimestamp(at + pools.MAX_AGE_SECONDS, UTC)},
        )
        index[vid] = pools.pool_token(blob)
    user = owner.docs[f'users/{owner.uid}']
    user[recurring_voices.INDEX] = index
    user['speaker_embedding'] = axis(1)  # far from both profiles: owner_safe
    payload, _ = owner.row('vf-voiced', BASE)
    voiced = copy.deepcopy(payload['transcript_segments'])
    voiced[0]['recurring_voice_id'] = 'rv-recurring'
    voiced[1]['recurring_voice_id'] = 'rv-candidate'
    owner.row('vf-voiced', BASE, transcript_segments=voiced)
    return owner


def voice_cases() -> list[dict]:
    owner = voice_owner()
    return [
        case('scripts-voices', owner, SCRIPTS, note='a suggestable recurring voice and a candidate'),
        detail('detail-poll-voices', owner, 'vf-voiced', [['status_poll', '1']]),
    ]


def detail_cases() -> list[dict]:
    owner = Owner('uid-test-conv-detail')
    live = dict(status='in_progress', private_cloud_sync_enabled=True)
    owner.row('d-live', BASE, **live)
    owner.row('d-recording', BASE - timedelta(minutes=1), recording=True, **live)
    owner.row('d-deleted', BASE - timedelta(minutes=2), deleted=True, discarded=True)
    owner.row('d-target', BASE - timedelta(minutes=3))
    owner.row('d-merged', BASE - timedelta(minutes=4), deleted=True, discarded=True, sync_merged_into='d-target')
    owner.row('d-gone-target', BASE - timedelta(minutes=5), deleted=True, discarded=True)
    owner.row(
        'd-merged-gone', BASE - timedelta(minutes=6), deleted=True, discarded=True, sync_merged_into='d-gone-target'
    )
    owner.row('d-locked', BASE - timedelta(minutes=7), is_locked=True)
    owner.row('d-discarded', BASE - timedelta(minutes=8), discarded=True)
    owner.row('d-other-source', BASE - timedelta(minutes=9), source='friend')
    owner.row('d-photos', BASE - timedelta(minutes=10))
    # Slice A (non-poll detail), on its own owner so the poll cases keep their seeds: a deferred
    # row Python does not enrich on a plain open (idle backlog, already processing). The row it
    # does enrich is not recordable (enrichment reaches Firebase Auth); Go's refusal of it is
    # TestDetailOpenEnrichmentOwed.
    opener = Owner('uid-test-conv-detail-open')
    opener.row(
        'o-deferred-idle',
        BASE - timedelta(minutes=1),
        deferred=True,
        idle_backlog={'period': '2026-12-08', 'releases': 1, 'opened_at': None},
    )
    opener.row('o-deferred-processing', BASE - timedelta(minutes=2), deferred=True, processing_deferred=True)
    opener.row('o-plain', BASE - timedelta(minutes=3))
    owner.put(
        f'users/{owner.uid}/conversations/d-photos/photos/p1',
        {
            'id': 'p1',
            'base64': 'aGVsbG8=',
            'description': 'Synthetic photo',
            'created_at': BASE,
            'discarded': False,
            'data_protection_level': 'standard',
        },
    )
    poll = [['status_poll', '1']]
    recap = {'CONVERSATIONS_V3_LIVE_RECAP_COHORT': f'uid:{owner.uid}'}
    return [
        detail('detail-poll-live', owner, 'd-live', poll, note='status_poll=1 on a row being recorded (macOS)'),
        detail('detail-poll-live-recap', owner, 'd-live', poll, env=recap, note='live recap cohort member'),
        detail('detail-poll-missing', owner, 'd-missing', poll),
        detail('detail-poll-recording', owner, 'd-recording', poll),
        detail('detail-poll-deleted', owner, 'd-deleted', poll),
        detail('detail-poll-merged', owner, 'd-merged', poll, note='sync bridge to a live target'),
        detail('detail-poll-merged-gone', owner, 'd-merged-gone', poll, note='sync bridge to a deleted target'),
        detail('detail-poll-locked', owner, 'd-locked', poll, note='locked, owner not paid: 402'),
        detail('detail-poll-discarded', owner, 'd-discarded', poll),
        detail('detail-poll-discarded-hidden', owner, 'd-discarded', poll + [['include_discarded', 'false']]),
        detail('detail-poll-discarded-shown', owner, 'd-discarded', poll + [['include_discarded', 'true']]),
        detail('detail-source-omi', owner, 'd-target', [['source', 'omi']]),
        detail('detail-source-omi-mismatch', owner, 'd-other-source', [['source', 'omi']]),
        detail('detail-source-other', owner, 'd-target', [['source', 'friend']]),
        detail('detail-poll-photos', owner, 'd-photos', poll),
        detail(
            'detail-open-deferred-idle', opener, 'o-deferred-idle', note='idle backlog: no enrichment on a plain open'
        ),
        detail('detail-open-deferred-processing', opener, 'o-deferred-processing', note='already enriching'),
        detail(
            'detail-open-explicit',
            opener,
            'o-plain',
            headers=[['X-Omi-Recording-Detail', '1']],
            note='explicit open (the phone app on a user tap): stays on Python by route rule',
        ),
    ]


def disclosure_cases() -> list[dict]:
    """A V3 card whose recordings lost time, lost their audio or cannot be verified
    (media_disclosure.project_card and pairing_allows). Every line, title and summary is invented."""
    poll = [['status_poll', '1']]
    out = []

    def span(start, end, **extra):
        return dict(extra, start=BASE + timedelta(seconds=start), end=BASE + timedelta(seconds=end))

    def add(name, recordings, *, card=None, marked=(), user=None, query=None, note='', opened=False):
        """One card c over `recordings` (id -> stored fields, None for a missing document)."""
        owner = Owner(f'uid-test-conv-cut-{name}')
        owner.docs[f'users/{owner.uid}'].update(user or {'created_at': BASE - timedelta(days=30)})
        fields = {'v3_derived': True, 'v3_recording_ids': list(recordings), 'source': 'omi', **(card or {})}
        owner.row('c', BASE, **fields)
        for rid, over in recordings.items():
            if over is not None and '/' not in rid:
                owner.row(rid, BASE, segments=0, **{'recording': True, 'source': 'omi', **over})
        for cid in marked:
            owner.put(f'users/{owner.uid}/deleted_conversations/{cid}', {'conversation_id': cid, 'deleted_at': CLOCK})
        item = detail(f'detail-poll-cut-{name}', owner, 'c', poll + (query or []), note=note)
        out.append(item)
        if opened:
            out.append(open_variant(item))

    mine = lambda start, end: span(start, end, conversation_id='c')  # noqa: E731
    other = lambda start, end: span(start, end, conversation_id='n')  # noqa: E731
    whole = {'claims': [mine(0, 7)]}
    kept = {'claims': [mine(0, 2.2), mine(4.8, 7)]}
    gap = {'transcript_segments': _cut_lines((0, 2), (5, 7))}
    add('whole', {'r': whole}, note='nothing deleted: the stored card', opened=True)
    preferences = {'starred': True, 'folder_id': 'work'}
    deleted = [span(2.2, 4.8)]
    add(
        'middle',
        {'r': {**kept, 'deleted_spans': deleted}},
        card=preferences,
        note='the middle line is gone',
        opened=True,
    )
    add('across', {'r': {**whole, 'deleted_spans': [span(4, 5.5)]}}, note='a cut across two lines drops both')
    add('all', {'r': {**whole, 'deleted_spans': [span(-1, 8)]}}, note='nothing left: 404', opened=True)
    add('elsewhere', {'r': {**whole, 'deleted_spans': [span(20, 30)]}}, note='a cut outside the card hides nothing')
    add('broken-span', {'r': {**whole, 'deleted_spans': [{'start': BASE}]}}, note='unreadable deletion: 404')
    add('neighbour-deleted', {'r': {'claims': [mine(0, 7), other(2.2, 4.8)]}}, marked=['n'], note='intent only')
    add('neighbour-live', {'r': {'claims': [*kept['claims'], other(2.2, 4.8)]}}, note='the owner has both cards')
    add('gone', {'r': None}, note='legacy: text and title without the other stored fields', opened=True)
    add('gone-marked', {'r': None}, marked=['r'])
    add('unnamed', {'r': {'claims': [other(0, 7)]}}, note='the recording does not name the card')
    add('unnamed-cut', {'r': {'claims': [], 'deleted_spans': [span(1, 2)]}})
    add('purging', {'r': {**whole, 'v3_audio_purge_pending': True}})
    add('half-locked', {'r': {'claims': [mine(0, 4.6)]}, 's': {
        'claims': [mine(4.6, 7)], 'is_locked': True, 'started_at': BASE + timedelta(seconds=4.6)}})  # fmt: skip
    add('pause', {'r': {'claims': [mine(0, 2)]}, 's': {'claims': [mine(5, 7)]}}, card=gap, note='silence is no cut')
    add('hole', {'r': {'claims': [mine(0, 2), mine(5, 7)]}}, card=gap, note='a hole in one recording is a cut')
    add('merged', {'a': {'deleted': True, 'sync_merged_into': 'b'}, 'b': {**whole, 'sync_merged_from': ['a']}},
        card={'v3_recording_ids': ['a']})  # fmt: skip
    add(
        'merged-unproven',
        {'a': {'deleted': True, 'sync_merged_into': 'b'}, 'b': whole},
        card={'v3_recording_ids': ['a']},
    )
    add('bad-id', {'x/y': None})
    add(
        'source-other',
        {'r': {**whole, 'deleted_spans': [span(4, 5.5)]}},
        card={'source': 'friend'},
        query=[['source', 'omi']],
    )
    add('source-omi', {'r': {**whole, 'deleted_spans': [span(4, 5.5)]}}, query=[['source', 'omi']])
    add('discarded', {'r': {**whole, 'deleted_spans': [span(4, 5.5)]}}, card={'discarded': True},
        query=[['include_discarded', 'false']])  # fmt: skip
    add('deferred', {'r': {**whole, 'deleted_spans': [span(4, 5.5)]}}, card={'deferred': True}, opened=True,
        note='a reduced card is never enriched')  # fmt: skip
    add('card-purging', {}, card={'v3_audio_purge_pending': True})
    add('card-erased', {}, card={'v3_audio_erased': True})
    late = {'created_at': BASE + timedelta(hours=1)}
    untrusted = {'capture_time_trust': 'untrusted', 'client_device_id': 'Synthetic-Device'}
    device = hashlib.sha256(b'synthetic-device').hexdigest()[:32]
    add('untrusted', {}, card=untrusted)
    add('untrusted-early', {}, card=untrusted, user=late, note='captured before the account: 404')
    add('untrusted-skew', {}, card=untrusted, user={'created_at': BASE + timedelta(minutes=14)})
    add('untrusted-device', {}, card=untrusted, user={
        **late, 'paired_pendants': {device: {'first_paired_at': BASE - timedelta(days=1)}}})  # fmt: skip
    add('untrusted-ended', {}, card={**untrusted, 'manual_end': True}, user=late)
    add('untrusted-recording', {'r': {**whole, **untrusted}}, user=late, note='the recording is withheld')
    silent = {'transcript_segments': [], 'structured': {'title': 'No speech detected'}}
    add('silent', {'r': whole}, card=silent, note='a Finish with no speech is the stored card', opened=True)
    add('live-late-claim', {'r': {'claims': [mine(0.5, 7)]}}, card={
        'status': 'in_progress', 'tile_state': 'live', 'structured': {'title': '', 'overview': ''}},
        note='still recording: the first claim starts after the card')  # fmt: skip
    add('emptied', {'r': whole}, card={'transcript_segments': []}, note='notes without their lines: 404')
    add('silent-middle', {'r': {**whole, 'deleted_spans': [span(2.2, 4.8)]}}, card=silent, note='nothing left: 404')
    add('boundary', {'r': {'claims': [mine(0.5, 7)]}}, card=preferences, opened=True)
    add('restored', {'r': whole}, card=preferences, opened=True)
    add('boundary-deleted', {'r': {'claims': [mine(0.5, 7)], 'deleted_spans': deleted}}, card=preferences, opened=True)
    add(
        'past-end',
        {'r': {'claims': [], 'deleted_spans': [span(8, 9)]}},
        card={**preferences, 'transcript_segments': _cut_lines((5, 9))},
        opened=True,
    )
    return out


def _cut_lines(*spans) -> list[dict]:
    return [
        {
            'id': f'c-s{n}',
            'text': f'Synthetic line {n}.',
            'speaker': 'SPEAKER_00',
            'is_user': True,
            'start': a,
            'end': b,
        }
        for n, (a, b) in enumerate(spans)
    ]


DERIVED = {
    f'{UNIT}-home-cutoff-absent-auto': (
        'Python certifies and creates users/{uid}/home_list_index/cutoff on first use (a write Go does not make, '
        'contract section 4). Go answers legacy, which is Python\'s own answer with no cutoff: '
        'home-unfenced-indexed records it.'
    ),
}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog='python -m parity.port_goldens.conv_cases')
    parser.add_argument('--out', help='case directory (default backend-go/parity/corpus/conversations-read)')
    args = parser.parse_args(argv)
    out = Path(args.out).resolve() if args.out else corpus_dir(UNIT)
    out.mkdir(parents=True, exist_ok=True)
    _setup_python()
    recorded = {}
    for path in out.glob('*.json'):
        if path.name not in {'MANIFEST.json', 'openapi.json'}:
            data = json.loads(path.read_text(encoding='utf-8'))
            recorded[data.get('id')] = data
    cases = (
        capture_owners()
        + form_cases()
        + part_absent_cases()
        + facts_cases()
        + tie_cases(recorded)
        + home_cases()
        + detail_cases()
        + hold_cases()
        + hidden_run_cases(recorded)
        + budget_cases(recorded)
        + sidecar_cases()
        + detail_path_cases()
        + unprovable_cases()
        + voice_cases()
    )
    cases += [open_variant(item) for item in cases if item['id'].startswith(f'{UNIT}-detail-poll-')]
    cases += capture_owners(certified=True)
    cases += disclosure_cases()  # last, as above: they draw nonces too
    seen = set()
    written = 0
    for item in cases:
        if item['id'] in seen:
            raise SystemExit(f'conv_cases: duplicate case {item["id"]}')
        seen.add(item['id'])
        if item['id'] in DERIVED:
            item['derived'] = DERIVED[item['id']]
        previous = recorded.get(item['id']) or {}
        # A recording is kept only for the request it answered: a changed given or when (a seed,
        # or a cursor page whose previous page now mints another cursor) must be recorded again.
        if previous.get('given') == item['given'] and previous.get('when') == item['when']:
            for field in ('then', 'python', 'expect_go'):
                if field in previous:
                    item[field] = previous[field]
        (out / f'{item["id"]}.json').write_text(canonical(item), encoding='utf-8')
        written += 1
    for path in out.glob(f'{UNIT}-*.json'):
        if path.stem not in seen:  # a case this generator no longer writes
            path.unlink()
    print(f'conv_cases: wrote {written} cases to {out}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
