"""Set-up shared by the worker and the writing instances of the push-wakes whole-chain harness.

The driver (``stack``) puts everything a process needs before its imports into the process environment
(``base_environment``); ``connect`` then points this process at one world: an emulator project, a Redis
database, the two rule resolvers (per account, and for every account) and that world's settings.

Not real in any process, exactly as in the repo's other emulator tests: the search index, the enrichment
Cloud Task, the usage-plan lookup, artifact storage. The GPU and its stored result are scripted
(``PAYLOAD``). Every socket a process opens from Python is checked to be loopback.
"""

from contextlib import ExitStack
import fcntl
from functools import lru_cache
import json
import logging
import os
from pathlib import Path
import traceback
from types import SimpleNamespace

from google.auth.credentials import AnonymousCredentials
from google.cloud import firestore
from prometheus_client import REGISTRY
import redis
import yaml

from config import reliability_experiments
from database import _client, batch_pipeline_projection_claim as claims, conversations, llm_usage
from database.batch_pipeline_store import FirestoreStore
from testing.hermetic_network import block_outbound_network
from utils import fair_use
from utils.sync import reprocess

BACKEND = Path(__file__).resolve().parents[2]
STAGE = 'dev'
NAMESPACE = f'batch_pipeline_{STAGE}'
# The per-account rule of the push path: the commit wake, the head-wait timer and the gone-head skip.
RULES = (reliability_experiments.COMMIT_WAKE_FLAG_KEY,)
# The per-account rule of the follow-up pushes. Apart from ``RULES``: a world switches it on its own.
PUSH_RULES = (reliability_experiments.BATCH_FOLLOWUP_PUSH_FLAG_KEY,)
# The rule that paces the scans. One switch for every account: a world has it on or off.
PACE = reliability_experiments.BATCH_SCAN_PACE_FLAG_KEY
# The rule of the follow-up scan's read of recent commits. Also one switch for every account.
RECENT = reliability_experiments.BATCH_FOLLOWUP_RECENT_READ_FLAG_KEY
# Addresses, queues, credentials and other deploy-time inputs are not settings of the batch path.
SKIP = ('URL', 'AUDIENCE', 'SERVICE_ACCOUNT', 'QUEUE', 'VENDOR', 'SHADOW', 'RECOVERY', 'WORKER', 'TASK', 'BUCKET')
# A synthetic account id says whether a world's rules admit it: ``pw-<run>-<class>-on-<n>`` is the cohort.
COHORT_MARK = 'on'

PAYLOAD = {
    'words': [
        {'word': 'We', 'timestamp': [0.0, 1.0]},
        {'word': 'discussed', 'timestamp': [1.0, 2.0]},
        {'word': 'the', 'timestamp': [2.0, 3.0]},
        {'word': 'project.', 'timestamp': [3.0, 4.0]},
    ],
    'diarization': {'turns': [{'start': 0.0, 'end': 10.0, 'speaker': 'SPEAKER_00'}]},
    'audio_seconds': 15,
    'speech_seconds': 4.0,
    'words_provider': 'parakeet',
}

KEEP = (
    'omi_firestore_billed_reads_by_origin',
    'omi_firestore_billed_writes_by_origin',
    'omi_batch_pipeline_commit_wake',
    'omi_batch_pipeline_commit_to_text_seconds',
    'omi_batch_pipeline_merge_wait_timer',
    'omi_batch_pipeline_merge_gone_head_skips',
    'omi_batch_pipeline_projection_followup_outcomes',
    'omi_batch_pipeline_projection_closing_retry',
    'omi_batch_pipeline_text_to_closed_seconds',
    'omi_batch_pipeline_followup_recent',
    'omi_batch_pipeline_followup_push',
    'omi_batch_pipeline_source_reuse',
    'omi_batch_leader_lease',
    'omi_batch_pipeline_sweep_writes',
    'omi_batch_projection_stock_passes',
    'omi_fallback',
)


def production_batch_settings(service: str) -> dict[str, str]:
    """The batch settings production runs ``service`` with, from the repo's own runtime-env file (literals only)."""
    document = yaml.safe_load((BACKEND / 'deploy' / 'runtime_env.yaml').read_text())
    env = document['environments']['prod']['cloud_run']['services'][service]['env']
    picked = {}
    for name, spec in env.items():
        value = spec.get('value') if isinstance(spec, dict) else spec
        if not name.startswith('BATCH_') or any(token in name for token in SKIP) or not isinstance(value, str):
            continue
        if '{' in value and 'schema_version' not in value:
            continue  # a deploy-time input, not a literal
        picked[name] = value
    return picked


@lru_cache(maxsize=1)
def serving_page_rows() -> int:
    """The assignment page the harness's writing instances run with.

    They take production's own literals (``base_environment``), so this is the page a stock read covers,
    not the plugin's fallback when the variable is unset.
    """
    settings = production_batch_settings('backend-integration')
    return int(settings.get('BATCH_PIPELINE_SERVING_SWEEP_PAGE_ROWS', '100'))


def base_environment(service: str) -> dict[str, str]:
    """What a harness process has in its environment before it imports the product."""
    return {
        **production_batch_settings(service),
        'OMI_ENV_STAGE': STAGE,
        'SYNC_TASKS_QUEUE': 'sync-jobs',
        'SYNC_TASKS_HANDLER_URL': 'https://fresh.invalid/v2/sync-jobs/run',
        'SYNC_TASKS_INVOKER_SA': 'invoker@example.invalid',
        'BATCH_PIPELINE_ENABLED': 'true',
        'BATCH_PIPELINE_PERCENT': '100',
        'SYNC_BACKFILL_ROUTING_ENABLED': 'false',
        'SYNC_ASSIGNMENT_CONTENTION_RETRY_ENABLED': 'true',
        'PROVIDER_MODE': 'offline',
        'GOOGLE_AUTH_DISABLE_GCE_CHECK': 'true',
        'GCE_METADATA_HOST': '127.0.0.1:9',
        'NO_PROXY': '127.0.0.1,localhost,::1',
        'no_proxy': '127.0.0.1,localhost,::1',
        # No development override: the rules are switched per account, through the resolver.
        reliability_experiments.ENV: '',
    }


def cohort(owner_id: str) -> bool:
    parts = owner_id.split('-')
    return len(parts) >= 5 and parts[3] == COHORT_MARK


class ContendedCallers(logging.Filter):
    """Diagnostics (``PUSH_CHAIN_TRACE=1``): name the batch code that ran each contended transaction."""

    def filter(self, record: logging.LogRecord) -> bool:
        names = [
            f'{Path(frame.filename).stem}.{frame.name}'
            for frame in traceback.extract_stack(limit=60)
            if '/utils/batch_pipeline/' in frame.filename or '/database/batch_pipeline' in frame.filename
        ]
        record.msg = f'{record.msg} callers={">".join(names[-6:])}'
        return True


class _SerializedStore(FirestoreStore):
    """Keep the emulator's collection locks out of timing comparisons.

    Even with one flight, the pump, admissions and both writers run transactions concurrently.
    A query can lock a whole collection in the emulator and cost an unrelated owner multiple
    two-second retries. Serialize only the batch transactions in one world. Each call opens its
    own descriptor so threads in one process contend just like the separate processes do.
    """

    def __init__(self, client, lock_path: str):
        super().__init__(NAMESPACE, firestore_client=client)
        self.lock_path = lock_path

    def run(self, body, *, before_attempt=None):
        with open(self.lock_path, 'a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            return super().run(body, before_attempt=before_attempt)


_network = ExitStack()


def connect(world: dict) -> SimpleNamespace:
    """Bind this process to one world.

    ``world``: project, redis_port, redis_db, rules, pace, pace_seconds, recent, settings."""
    host = os.environ.get('FIRESTORE_EMULATOR_HOST', '')
    if not host.startswith(('127.0.0.1:', 'localhost:')):
        raise RuntimeError('loopback Firestore emulator required')
    _network.enter_context(block_outbound_network())
    if os.environ.get('PUSH_CHAIN_TRACE'):
        logging.getLogger('database.firestore_transaction_retry').addFilter(ContendedCallers())
    os.environ.update({name: str(value) for name, value in (world.get('settings') or {}).items()})
    os.environ[reliability_experiments.ENV] = ''
    client = firestore.Client(project=world['project'], credentials=AnonymousCredentials())
    _client._firestore_client = client
    shared = redis.Redis(host='127.0.0.1', port=int(world['redis_port']), db=int(world['redis_db']), socket_timeout=1.0)
    claims._redis_client = lambda: shared  # the owner claim is shared by every instance of the world
    fair_use.redis_client = shared  # the usage counters run Lua
    fair_use.FAIR_USE_ENABLED = True
    llm_usage.resolve_usage_plan_id = lambda *args, **kwargs: 'pro'
    conversations.invalidate_people_stats_cache = lambda *_: None
    conversations._sync_conversation_search_index = lambda *_: None
    conversations._delete_conversation_search_index = lambda *_: None
    conversations.get_conversation = lambda owner, cid: (
        client.collection('users').document(owner).collection('conversations').document(cid).get().to_dict()
    )
    reprocess._enqueue = lambda row: None
    # One rule set per world, admitted for the cohort accounts only: what a flag-store rule with those
    # accounts on its allow list answers. Every other account, and every other rule, reads off.
    rules = frozenset(world.get('rules') or ())
    unknown = rules - set(RULES) - set(PUSH_RULES)
    if unknown:
        raise ValueError(f'not a push rule: {sorted(unknown)}')
    resolver = lambda name, uid: name in rules and cohort(uid)
    # The scan-pace rule at 100 % (or absent): what the flag store answers for "every account". A world
    # with a pace of its own carries it where an operator would put it: on the rule's payload.
    pace = world.get('pace') is True
    # Rule batch_followup_recent_read at 100 % (or absent), the same kind of answer.
    recent = world.get('recent') is True
    everyone = lambda name: (pace and name == PACE) or (recent and name == RECENT)
    seconds = world.get('pace_seconds')
    payload = json.dumps({'interval_seconds': float(seconds)}) if pace and seconds else None
    everyone_payload = lambda name: payload if name == PACE else None
    reliability_experiments.configure_resolver(resolver, None, everyone=everyone, everyone_payload=everyone_payload)
    lock = world.get('transaction_lock')
    store = _SerializedStore(client, lock) if lock else FirestoreStore(NAMESPACE, firestore_client=client)
    return SimpleNamespace(
        client=client, store=store, redis=shared, resolver=resolver, rules=rules, pace=pace, recent=recent
    )


def metrics_snapshot(extra: dict | None = None) -> dict:
    samples = []
    for metric in REGISTRY.collect():
        if not metric.name.startswith(KEEP):
            continue
        for sample in metric.samples:
            if sample.name.endswith(('_created', '_bucket')) or not sample.value:
                continue
            samples.append([sample.name, dict(sample.labels), sample.value])
    return {'samples': samples, **(extra or {})}


def write_json(path: str, value: dict) -> None:
    target = Path(path)
    scratch = target.with_suffix(target.suffix + '.tmp')
    scratch.write_text(json.dumps(value))
    scratch.replace(target)
