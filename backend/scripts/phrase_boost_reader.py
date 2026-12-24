"""Pod-local aggregate reader. No listener, identity issuer or live client is installed.

Only a trusted adapter may supply independently attested connection, inventory and
approval data. A request is a comparison against those facts, never their source.
"""

from collections import Counter
from contextlib import closing
from dataclasses import dataclass
from http.client import HTTPConnection
import math
from pathlib import Path
import sqlite3
import time
from typing import Any, Callable

from prometheus_client.parser import text_string_to_metric_families

from scripts.integration_canary_metrics import Refused, require
from scripts.phrase_boost_gate import ASR, BOOST, CAP, REQUESTS, worker

NS = 'prod-omi-backend'
MAIN = 'prod-omi-batch-pipeline-worker'
PB = MAIN + '-pb'
INSTANCE = 'app.kubernetes.io/instance'
FLAG = 'BATCH_PIPELINE_PARAKEET_PHRASE_BOOSTING_ENABLED'
START = 'BATCH_PIPELINE_PHRASE_CANARY_STARTED_AT'
AGE = 'omi_batch_worker_loop_age_seconds'
PHASE_SECONDS = {'qualify': 60, 'watch': CAP, 'rollback': 5400, 'cleanup': 600}
MAX_PAGE = 16 * 1024 * 1024
Incarnation = tuple[str, str, int]
Resource = dict[str, Any]


def incarnation(pod: Resource) -> Incarnation:
    (status,) = [s for s in pod['status']['containerStatuses'] if s['name'] == 'worker']
    uid = pod['metadata']['uid']
    require(uid and status['containerID'] and status['ready'] and 'running' in status['state'], 'worker_not_running')
    return uid, status['containerID'], status['restartCount']


@dataclass(frozen=True)
class Request:
    phase: str
    target: Incarnation
    boosted: bool
    start: int | None = None


@dataclass(frozen=True)
class Grant:
    request_id: str
    request: Request
    issued: float
    expires: float
    phase_open: float
    phase_end: float
    deployment_uid: str
    image: str


@dataclass(frozen=True)
class Evidence:
    """Obtained again on completion. Revocation or unavailable authority returns None."""

    peer_uri: str
    server_uri: str
    grant: Grant
    pod: Resource
    replica_set: Resource
    deployment: Resource


def _owner(obj: Resource, owner: Resource, kind: str) -> None:
    (ref,) = [item for item in obj['metadata']['ownerReferences'] if item.get('controller')]
    meta = owner['metadata']
    require(meta['namespace'] == NS and not meta.get('deletionTimestamp'), 'owner_unavailable')
    require((ref['kind'], ref['uid'], ref['name']) == (kind, meta['uid'], meta['name']), 'wrong_owner')


def validate(request: Request, evidence: Evidence | None, now: float) -> Grant:
    if evidence is None:
        raise Refused('access_unavailable')
    grant = evidence.grant
    phase = request.phase
    require(phase in PHASE_SECONDS and grant.request == request and bool(grant.request_id), 'wrong_grant')
    require(evidence.peer_uri == f'urn:omi:control:pb:{phase}', 'wrong_peer')
    require(evidence.server_uri == f'urn:omi:prod-omi-gke:{NS}:pb-metrics:{request.target[0]}', 'wrong_reader')
    require(grant.phase_open <= grant.issued <= now < grant.expires <= grant.phase_end, 'expired')
    require(grant.expires - grant.issued <= 60 and grant.phase_end - grant.phase_open <= PHASE_SECONDS[phase], 'ttl')

    pod = evidence.pod
    _owner(pod, evidence.replica_set, 'ReplicaSet')
    _owner(evidence.replica_set, evidence.deployment, 'Deployment')
    deployment = evidence.deployment['metadata']
    meta = pod['metadata']
    instance = deployment['name']
    require(instance in (MAIN, PB) and deployment['uid'] == grant.deployment_uid, 'wrong_deployment')
    require(meta['namespace'] == NS and meta['labels'][INSTANCE] == instance, 'wrong_pool')
    require(not meta.get('deletionTimestamp') and pod['status']['phase'] == 'Running', 'terminating')
    require(any(c['type'] == 'Ready' and c['status'] == 'True' for c in pod['status']['conditions']), 'not_ready')
    require(incarnation(pod) == request.target, 'worker_changed')
    (container,) = [c for c in pod['spec']['containers'] if c['name'] == 'worker']
    require(container['image'] == grant.image and '@sha256:' in grant.image, 'wrong_image')
    env = {row['name']: row.get('value') for row in container['env']}
    require(len(env) == len(container['env']) and env['BATCH_PIPELINE_WORKER_PROCESSES'] == '2', 'wrong_pumps')
    require(env.get(FLAG, 'false') == str(request.boosted).lower(), 'wrong_decoder')
    if instance == PB:
        require(request.start and env[START] == str(request.start), 'wrong_epoch')
    else:
        require(START not in env, 'unexpected_epoch')
    if phase == 'watch':
        require(request.start and request.start <= now and grant.phase_end <= request.start + CAP, 'watch_cutoff')
        require(request.boosted == (instance == PB), 'wrong_arm')
    elif phase == 'rollback':
        require(instance == PB and not request.boosted, 'wrong_restart')
    elif phase == 'cleanup':
        require(instance == MAIN and request.boosted and request.start and now - request.start >= 7200, 'not_full')
    else:
        require(instance == MAIN and request.start is None, 'wrong_primary')
    return grant


class Ledger:
    """Authority-side single-use ledger. Provision once per approved run, never on reader startup."""

    def __init__(self, path: Path):
        self.path = path

    def provision(self):
        self.path.touch(mode=0o600, exist_ok=False)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute('CREATE TABLE used (id TEXT PRIMARY KEY)')
            db.execute('CREATE TABLE pins (phase TEXT PRIMARY KEY, uid TEXT, container TEXT, restarts INTEGER)')

    def consume(self, grant: Grant):
        request = grant.request
        # mode=rw refuses a missing ledger. Commit the claim even if the subsequent read fails.
        try:
            with closing(sqlite3.connect(self.path.resolve().as_uri() + '?mode=rw', uri=True, timeout=1)) as db, db:
                db.execute('INSERT INTO used VALUES (?)', (grant.request_id,))
                if request.phase == 'qualify':
                    db.execute("INSERT INTO pins (phase) VALUES ('qualify')")
                if request.phase == 'rollback' or (request.phase == 'watch' and request.boosted):
                    if request.phase == 'rollback':
                        trial = db.execute("SELECT uid FROM pins WHERE phase='watch'").fetchone()
                        require(not trial or trial[0] != request.target[0], 'old_trial')
                    db.execute('INSERT OR IGNORE INTO pins VALUES (?, ?, ?, ?)', (request.phase, *request.target))
                    pin = db.execute(
                        'SELECT uid, container, restarts FROM pins WHERE phase=?', (request.phase,)
                    ).fetchone()
                    require(pin == request.target, 'incarnation_changed')
        except sqlite3.Error:
            raise Refused('ledger_unavailable_or_used') from None


def _page() -> str:
    # Numeric loopback only. No configurable destination, proxy, redirects or retries.
    with closing(HTTPConnection('127.0.0.1', 8080, timeout=4)) as conn:
        conn.request('GET', '/metrics')
        with conn.getresponse() as response:
            size = response.length
            require(response.status == 200 and size is not None and 0 < size <= MAX_PAGE, 'bad_response')
            raw = response.read(size)
            require(len(raw) == size, 'short_body')
            return raw.decode('utf-8')


def _ages(page: str) -> list[float]:
    ages: dict[str, float] = {}
    for family in text_string_to_metric_families(page):
        for sample in family.samples:
            if sample.name == AGE:
                index = sample.labels['worker_process']
                require(index not in ages and math.isfinite(sample.value) and sample.value >= 0, 'invalid_clock')
                ages[index] = sample.value
            elif sample.name.startswith(
                (BOOST, ASR + 'windows_', ASR + 'audio_seconds_', ASR + 'gpu_seconds_')
            ) or sample.name in (REQUESTS, 'omi_batch_pipeline_correctness_transitions_total'):
                require(sample.labels.get('worker_process') in ('0', '1'), 'unknown_pump')
    require(set(ages) == {'0', '1'}, 'missing_clock')
    return list(ages.values())


OUTPUT = frozenset(
    {'hit', 'miss', 'failed', 'requests', 'windows', 'untimed', 'failures', 'empty', 'gpu_seconds', 'audio_seconds'}
)


class Reader:
    """Fixed operation behind the future authenticated listener. Never expose raw exposition."""

    def __init__(self, attest: Callable[[Request], Evidence | None], ledger: Ledger):
        self.attest = attest
        self.ledger = ledger

    def read(
        self,
        request: Request,
        *,
        method: str = 'GET',
        path: str = '/metrics',
        body: bytes = b'',
        forwarded: bool = False,
    ) -> Counter[str]:
        require((method, path, body, forwarded) == ('GET', '/metrics', b'', False), 'wrong_operation')
        started = time.monotonic()
        try:
            grant = validate(request, self.attest(request), time.time())
            self.ledger.consume(grant)
            # Waiting on the durable claim can cross a phase boundary.
            require(time.time() < grant.expires and time.monotonic() - started < 5, 'expired')
            page = _page()
            ages = _ages(page)
            totals = worker(page, 2, request.boosted)
            require(validate(request, self.attest(request), time.time()) == grant, 'approval_changed')
            elapsed = time.monotonic() - started
            require(0 <= elapsed < 5 and max(ages) + elapsed < 60, 'stale_scrape')
            return Counter({key: totals[key] for key in OUTPUT if key in totals})
        except Refused:
            raise
        except Exception:
            raise Refused('reader_unavailable') from None
