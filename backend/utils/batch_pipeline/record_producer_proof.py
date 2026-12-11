"""Read-only pod/abandon proof plus opt-in server-observed token leases.

Contract 2 (pushd custody C0, SCA-8610): a token names its producer engine (absent means
``pusher``), and a proof releases a pushd token by pod absence only when the reader that
built the proof's query recorded that it covered pushd pods. File, legacy and hand-built
proofs cover ``pusher`` only, so they always hold pushd tokens.
"""

from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
from urllib.parse import quote
import time
from config.record_audio import PRODUCER_START_MARGIN_SECONDS
from config import record_seal_rules as lease

NAMESPACE = 'prod-omi-backend'
# Raised only together with the admission probe's expected table (.github/scripts).
PRODUCER_PROOF_CONTRACT = 2
POD_ENGINE_LABEL = 'app.kubernetes.io/name'
# Ordered: the selector lists engines in this order.
PRODUCER_ENGINES = ('pusher', 'pushd')
DEFAULT_COVERAGE = frozenset({'pusher'})
DUAL_COVERAGE = frozenset(PRODUCER_ENGINES)


class _ReaderCoverage(frozenset):
    """Engines the reader's own query covered. Only ``parse_queried_pod_proof`` makes one."""


def producer_proof_coverage(value=None):
    """``RECORD_PRODUCER_PROOF_COVERAGE``: absent or ``pusher`` is today's query; ``pusher,pushd`` is dual.

    Any other value raises, so a typo never widens or narrows the proof silently.
    """
    if value is None:
        value = lease.producer_proof_coverage_value()
    engines = frozenset(part.strip() for part in value.split(',') if part.strip()) or DEFAULT_COVERAGE
    if engines not in (DEFAULT_COVERAGE, DUAL_COVERAGE):
        raise ValueError('record producer proof coverage must be "pusher" or "pusher,pushd"')
    return engines


def pod_selector(coverage):
    """The label selector a reader with this coverage must query, in one LIST."""
    if coverage == DEFAULT_COVERAGE:
        return f'{POD_ENGINE_LABEL}=pusher'
    if coverage == DUAL_COVERAGE:
        return f'{POD_ENGINE_LABEL} in ({",".join(PRODUCER_ENGINES)})'
    raise ValueError('unsupported producer proof coverage')


def pod_list_path(coverage):
    return f'/api/v1/namespaces/{NAMESPACE}/pods?labelSelector=' + quote(pod_selector(coverage), safe='')


def proof_coverage(proof):
    """Engines a proof may release by pod absence. Only a reader-built proof covers pushd."""
    coverage = proof.get('coverage') if isinstance(proof, dict) else None
    return coverage if type(coverage) is _ReaderCoverage else DEFAULT_COVERAGE


def _timestamp(value):
    parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError('timezone-aware producer proof required')
    return parsed.timestamp()


def load_pusher_pod_proof(path, captured_at):
    return parse_pusher_pod_proof(Path(path).read_bytes(), captured_at)


def parse_pusher_pod_proof(payload, captured_at):
    """File/legacy parser: pusher pods only, and the proof covers ``pusher`` only."""
    return _parse_pod_proof(payload, captured_at, DEFAULT_COVERAGE)


def parse_queried_pod_proof(payload, captured_at, coverage):
    """Parse the LIST a reader made with ``pod_selector(coverage)``, recording that coverage."""
    proof = _parse_pod_proof(payload, captured_at, coverage)
    proof['coverage'] = _ReaderCoverage(coverage)
    return proof


def _parse_pod_proof(payload, captured_at, coverage):
    """Shared parser; callers never need to persist cluster inventory."""
    labels = frozenset(coverage)
    if labels not in (DEFAULT_COVERAGE, DUAL_COVERAGE):
        raise ValueError('unsupported producer proof coverage')
    raw = json.loads(payload)
    captured = _timestamp(captured_at)
    if not math.isfinite(captured) or not 0 <= time.time() - captured <= 300:
        raise ValueError('fresh pod inventory required')
    if (
        raw.get('kind') not in {'List', 'PodList'}
        or raw.get('apiVersion') != 'v1'
        or not (raw.get('metadata') or {}).get('resourceVersion')
        or (raw.get('metadata') or {}).get('continue')
        or not isinstance(raw.get('items'), list)
    ):
        raise ValueError('authoritative pod list required')
    pods = {}
    pushd_pods = 0
    for item in raw['items']:
        metadata = item.get('metadata') or {}
        name = metadata.get('name')
        if (
            metadata.get('namespace') != NAMESPACE
            or not isinstance(name, str)
            or not name
            or (metadata.get('labels') or {}).get(POD_ENGINE_LABEL) not in labels
            or name in pods
        ):
            raise ValueError('scoped producer pod list required')
        pushd_pods += int(metadata['labels'][POD_ENGINE_LABEL] == 'pushd')
        statuses = (item.get('status') or {}).get('containerStatuses') or []
        starts = []
        for status in statuses:
            started = ((status.get('state') or {}).get('running') or {}).get('startedAt')
            if not started:
                starts = []
                break
            value = _timestamp(started)
            if not math.isfinite(value) or value > captured:
                raise ValueError('invalid pod start proof')
            starts.append(value)
        # Every regular container must be newer to prove a process restart.
        # An unknown/mixed-age sidecar makes the proof conservative.
        pods[name] = min(starts) if starts else None
    return {
        'namespace': NAMESPACE,
        'captured_at': captured,
        'resource_version': raw['metadata']['resourceVersion'],
        'pods': pods,
        'pushd_pods': pushd_pods,
        'file_sha256': hashlib.sha256(payload).hexdigest(),
    }


def require_fresh_proof(proof):
    # The shared predicate validates namespace and shape even with no tokens.
    if proof is None or not producer_tokens_dead({}, proof):
        raise ValueError('fresh authoritative inventory required')
    if not proof.get('resource_version'):
        raise ValueError('authoritative inventory required')


def _inventory_receipt(receipt, proof):
    require_fresh_proof(proof)
    return {
        **receipt,
        'captured_at': min(receipt['captured_at'], proof['captured_at']),
        'event': 'record_pushd_token_inventory',
        'pushd_pods': proof['pushd_pods'],
        'resource_version': proof['resource_version'],
        'contract': PRODUCER_PROOF_CONTRACT,
    }


def inventory_receipt(receipt, proof):
    if proof_coverage(proof) != DUAL_COVERAGE:
        raise ValueError('dual producer inventory required')
    return _inventory_receipt(receipt, proof)


def operator_inventory_receipt(receipt, payload, captured_at):
    """Inspect a dual LIST for the final count. Emit only aggregate metadata."""
    return _inventory_receipt(receipt, _parse_pod_proof(payload, captured_at, DUAL_COVERAGE))


def producer_tokens_dead(tokens, proof, *, producers_stopped=False, uid=None, row=None, job=None, lease_shadow=False):
    if not isinstance(tokens, dict):
        return False
    proof_valid = proof is not None and (
        proof.get('namespace') == NAMESPACE
        and isinstance(proof.get('pods'), dict)
        and 0 <= time.time() - proof.get('captured_at', 0) <= 300
    )
    if proof is not None and not proof_valid and not tokens:
        return False  # Cluster repair also uses the empty map to validate inventory freshness.
    use_lease = lease.token_lease_serving(uid) or (lease_shadow and lease.token_lease_mode() != 'off')
    now = time.time()
    for value in tokens.values():
        if value is True:
            if not producers_stopped or (proof is not None and not proof_valid):
                return False
            continue  # Explicit operator fallback for pre-identity tokens only.
        if not isinstance(value, dict):
            return False
        # Absent means a Python pusher token. An engine outside the allow-list is never dead.
        engine = value.get('producer_engine', 'pusher')
        if engine not in PRODUCER_ENGINES:
            return False
        pod, started = value.get('pod'), value.get('process_started_at')
        if (
            not isinstance(started, (int, float))
            or isinstance(started, bool)
            or not math.isfinite(started)
            or not 0 < started
        ):
            return False
        # Only serve can mint the podless custody fence. Its own observed
        # lease remains its exit after rollback; frame pod proof is unchanged.
        if pod == '' and value.get('signal_source') == 'custody_append':
            if not lease.token_lease_lapsed(value, now, row=row, job=job):
                return False
            continue
        if use_lease:
            clocks = lease.token_lease_clocks(value, row=row, job=job)
            if clocks:
                signal = lease.lease_timestamp(value.get('last_signal_at'))
                abandoned = lease.lease_timestamp(value.get('abandoned_at'))
                # Observed activity supersedes earlier stoppage evidence, even
                # if a stale token still carries that evidence after renewal.
                # A computed stock seed is never evidence of activity.
                if signal and (
                    (abandoned and abandoned >= started and signal > abandoned)
                    or (proof_valid and signal > proof['captured_at'])
                ):
                    return False
                if lease.token_lease_lapsed(value, now, row=row, job=job):
                    continue
                # A custody uploader can outlive its pusher. Actual server
                # signals re-fence an abandoned/gone identity. A computed stock
                # seed is not a live signal and preserves the original proofs.
                if 'last_signal_at' in value:
                    return False
        if 'abandoned_at' in value:
            abandoned = value['abandoned_at']
            if (
                not isinstance(abandoned, (int, float))
                or isinstance(abandoned, bool)
                or not math.isfinite(abandoned)
                or abandoned < started
            ):
                return False
            continue  # Producer attested stoppage after settling all executor I/O.
        if (
            not isinstance(pod, str)
            or not pod
            or not proof_valid
            or started + PRODUCER_START_MARGIN_SECONDS > proof['captured_at']
        ):
            return False
        if engine not in proof_coverage(proof):
            return False  # This proof's query never listed this engine's pods: absence proves nothing.
        if pod not in proof['pods']:
            continue
        current_start = proof['pods'][pod]
        if current_start is None or current_start <= started + PRODUCER_START_MARGIN_SECONDS:
            return False
    return True


def leases_would_release(tokens, proof, *, uid=None, row=None, job=None, producers_stopped=False):
    """Content-free shadow diagnostic; never grants write authority."""
    return bool(
        tokens
        and lease.token_lease_mode() != 'off'
        and producer_tokens_dead(
            tokens,
            proof,
            uid=uid,
            row=row,
            job=job,
            producers_stopped=producers_stopped,
            lease_shadow=True,
        )
        and any(lease.token_lease_lapsed(value, time.time(), row=row, job=job) for value in tokens.values())
    )
