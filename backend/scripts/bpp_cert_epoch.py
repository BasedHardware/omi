#!/usr/bin/env python3
# LIFECYCLE: permanent
"""Provision, freeze, unfreeze or restore the batch privacy certificate global epoch (SCA-3508).

`batch_pipeline_privacy_global/epoch` = {value, seq, frozen, updated_at, reason}.
A missing, malformed or frozen document makes every process accept and mint no
certificate, so nothing creates it implicitly. Every write is a compare-and-set
on the document's update time, so two operators can never both write a seq.

Console edit (runbook: backend/docs/runbooks/bpp-cert-epoch.md):
  freeze --apply     refuses while L1 (LIVE_PRIVACY_LEASE) is on anywhere; writes
                     frozen=true at seq+1 with a new value, then waits for fleet
                     convergence and the drain; it exits nonzero (and the freeze
                     stays) when either cannot be verified or external work is
                     still open at the cap.
  (edit)
  unfreeze --apply   writes frozen=false at seq+2 with a new value.

Restore:
  restore-prepare    verifies BPP_CERT_MODE and LIVE_PRIVACY_LEASE are off on every
                     Cloud Run revision with running instances (revision env) and on
                     every listen, pusher and worker pod (pod env), then drains.
  (restore)
  restore-finish --apply
                     re-verifies the modes are still off, then writes a fresh
                     epoch whose seq is above the highest in this script's receipt
                     log, the document's own and the server clock in ms, and reads it back.
  (turn the modes back on)

Read-only against GCP except the epoch document: GMP queries, `gcloud run
revisions describe` and `kubectl get pods`. Dry run unless `--apply`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import time
from typing import Iterable, Protocol

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from google.api_core.exceptions import AlreadyExists, FailedPrecondition, NotFound
from google.cloud import firestore

from database.operator_firestore import operator_firestore_database, resolve_operator_project
from database import batch_privacy_cert as cert
from database.batch_privacy_cert import EPOCH_COLLECTION, EPOCH_DOCUMENT

# --- bounds, each with its source --------------------------------------------------------------
# Firestore's server-enforced maximum transaction lifetime (database.batch_privacy_cert).
# A transaction that accepted cached authority before convergence has committed
# or failed by convergence + this, including a Commit whose outcome was unknown.
TXN_DRAIN_SECONDS = cert.FIRESTORE_TRANSACTION_LIFETIME_SECONDS
# A process serves an epoch read for at most this long after it SENT the read,
# so no process accepts under a superseded epoch past write + this (+ skew).
CONVERGENCE_BOUND_SECONDS = cert.EPOCH_CACHE_SECONDS
CLOCK_SKEW_SECONDS = 5.0


def external_call_timeouts() -> dict[str, tuple[float, str]]:
    """Longest configured client timeout of each external call a pre-call permit guards."""
    from utils.stt import modulate_batch, soniox_batch
    from utils.llm.model_config import FOREGROUND_REQUEST_TIMEOUT_SECONDS

    modulate = modulate_batch.MODULATE_TIMEOUT
    return {
        'soniox_batch_stt': (
            float(soniox_batch.DEADLINE_SECONDS) + 5.0,
            'utils/stt/soniox_batch.py DEADLINE_SECONDS + the 5 s cleanup DELETE timeout',
        ),
        'modulate_batch_stt': (
            sum(float(part or 0.0) for part in (modulate.connect, modulate.write, modulate.read, modulate.pool)),
            'utils/stt/modulate_batch.py MODULATE_TIMEOUT (connect + write + read + pool)',
        ),
        'summary_llm': (
            max(120.0, float(FOREGROUND_REQUEST_TIMEOUT_SECONDS)),
            'utils/llm/clients.py get_llm default request_timeout (120 s); '
            'utils/llm/model_config.py FOREGROUND_REQUEST_TIMEOUT_SECONDS',
        ),
    }


def external_drain_cap() -> float:
    return max(seconds for seconds, _source in external_call_timeouts().values())


MODE_SWITCHES = ('BPP_CERT_MODE', 'LIVE_PRIVACY_LEASE')
_OFF_VALUES = frozenset({'', 'off', 'false', '0'})


def switch_off(name: str, env: dict[str, str | None]) -> bool:
    """Off exactly as the process reads it. A value the pod spec cannot show is not off."""
    if name not in env:
        return True
    raw = env[name]
    if raw is None:  # valueFrom: not resolvable from the spec
        return False
    if name == 'BPP_CERT_MODE':
        return cert.mode({name: raw}) == 'off'
    return raw.strip().lower() in _OFF_VALUES


# --- fleet readers (injectable) ----------------------------------------------------------------
@dataclass(frozen=True)
class Sample:
    labels: dict[str, str]
    value: float
    at: float  # unix time of the scraped sample


@dataclass(frozen=True)
class Revision:
    service: str
    revision: str
    instances: int
    env: dict[str, str | None]
    digest: str


@dataclass(frozen=True)
class Pod:
    workload: str
    name: str
    env: dict[str, str | None]
    digest: str


class Fleet(Protocol):
    def epoch_seen(self) -> list[Sample]: ...

    def inflight(self) -> list[Sample]: ...

    def revisions(self) -> list[Revision]:
        """Cloud Run revisions of the participating services that have running instances."""
        ...

    def pods(self) -> list[Pod]:
        """Running listen, pusher and batch worker pods."""
        ...


class Clock(Protocol):
    def now(self) -> float: ...

    def sleep(self, seconds: float) -> None: ...


class WallClock:
    def now(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


class _NoFleet:
    """Provision reads no fleet state."""

    def epoch_seen(self) -> list[Sample]:
        return []

    def inflight(self) -> list[Sample]:
        return []

    def revisions(self) -> list[Revision]:
        return []

    def pods(self) -> list[Pod]:
        return []


def label(sample: Sample, name: str) -> str | None:
    """A process-reported label; a scrape target label of the same name renames it ``exported_*``."""
    return sample.labels.get(f'exported_{name}', sample.labels.get(name))


def process_of(sample: Sample) -> tuple[str, str, str]:
    return (label(sample, 'service') or '', label(sample, 'revision') or '', label(sample, 'pod') or '')


def host_of(sample: Sample) -> str:
    """The scrape target instance (Cloud Run instance, GKE pod), else the reporting host."""
    pod = label(sample, 'pod') or ''
    return sample.labels.get('instance') or pod.rsplit(':', 1)[0]


def _seq(sample: Sample) -> int | None:
    raw = sample.labels.get('seq')
    return int(raw) if raw is not None and raw.isdigit() else None


def latest(samples: Iterable[Sample]) -> dict[tuple[tuple[str, str], ...], Sample]:
    """Per series, the newest sample; retired series (value 0) are dropped."""
    out: dict[tuple[tuple[str, str], ...], Sample] = {}
    for sample in samples:
        key = tuple(sorted(sample.labels.items()))
        if key not in out or sample.at > out[key].at:
            out[key] = sample
    return {key: sample for key, sample in out.items() if sample.value > 0 or 'kind' in sample.labels}


@dataclass
class Census:
    ok: bool
    blocking: list[str] = field(default_factory=list)
    legacy: list[str] = field(default_factory=list)
    processes: int = 0


def reconcile(fleet: Fleet, samples: list[Sample], since: float, legacy_digests: frozenset[str]) -> Census:
    """Every instance of every revision with running instances, and every pod, reported after ``since``.

    A revision or pod that reports nothing is legacy only when its image digest
    was acknowledged as built before the certificate code; missing telemetry is never zero.
    """
    census = Census(ok=True)
    fresh = [sample for sample in samples if sample.at >= since]
    census.processes = len({process_of(sample) for sample in fresh})
    for revision in fleet.revisions():
        hosts = {
            host_of(sample)
            for sample in fresh
            if label(sample, 'service') == revision.service and label(sample, 'revision') == revision.revision
        }
        if not hosts and revision.digest in legacy_digests:
            census.legacy.append(f'{revision.service}/{revision.revision}@{revision.digest}')
        elif len(hosts) < revision.instances:
            census.blocking.append(
                f'{revision.service}/{revision.revision}: {len(hosts)} of {revision.instances} instances reported'
            )
    reporting = {host_of(sample) for sample in fresh} | {(label(s, 'pod') or '').rsplit(':', 1)[0] for s in fresh}
    for pod in fleet.pods():
        if pod.name in reporting:
            continue
        if pod.digest in legacy_digests:
            census.legacy.append(f'{pod.workload}/{pod.name}@{pod.digest}')
        else:
            census.blocking.append(f'{pod.workload}/{pod.name}: no report')
    census.ok = not census.blocking
    return census


def converged(samples: list[Sample], freeze_seq: int, now: float) -> list[str]:
    """Processes that may still accept under an epoch below ``freeze_seq``."""
    blocking = []
    for sample in latest(samples).values():
        frozen, seq = sample.labels.get('frozen'), _seq(sample)
        if frozen != 'false' or seq is None:
            continue  # frozen or no epoch: accepts nothing
        if seq >= freeze_seq:
            blocking.append(f'{process_of(sample)}: unfrozen at seq {seq} during the freeze')
        elif sample.value + CLOCK_SKEW_SECONDS > now:
            blocking.append(f'{process_of(sample)}: serves seq {seq} until {sample.value:.0f}')
    return blocking


def open_attempts(samples: list[Sample], kind: str, below_seq: int | None, since: float) -> float:
    total = 0.0
    for sample in latest(samples).values():
        if sample.labels.get('kind') != kind or sample.at < since:
            continue
        seq = _seq(sample)
        if below_seq is None or seq is None or seq < below_seq:
            total += sample.value
    return total


# --- receipts ----------------------------------------------------------------------------------
class Receipts:
    def __init__(self, path: Path):
        self.path = path

    def entries(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text().splitlines() if line.strip()]

    def max_seq(self) -> int:
        return max((entry['seq'] for entry in self.entries() if type(entry.get('seq')) is int), default=0)

    def last(self, action: str) -> dict | None:
        found = [entry for entry in self.entries() if entry.get('action') == action]
        return found[-1] if found else None

    def append(self, entry: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open('a') as handle:
            handle.write(json.dumps(entry, sort_keys=True) + '\n')


# --- the epoch document ------------------------------------------------------------------------
def new_value() -> str:
    return secrets.token_hex(16)


def _reference(client):
    return client.collection(EPOCH_COLLECTION).document(EPOCH_DOCUMENT)


def _server_ms(snapshot) -> int:
    read_time = getattr(snapshot, 'read_time', None)
    return int(read_time.timestamp() * 1000) if read_time is not None else 0


def status(client) -> dict:
    snapshot = _reference(client).get()
    if not snapshot.exists:
        return {'exists': False}
    data = snapshot.to_dict() or {}
    return {'exists': True, 'seq': data.get('seq'), 'frozen': data.get('frozen'), 'reason': data.get('reason')}


def _write(client, snapshot, fields: dict) -> None:
    """Compare-and-set on the read's update time: a concurrent operator's write makes this fail."""
    fields = {**fields, 'updated_at': firestore.SERVER_TIMESTAMP}
    reference = _reference(client)
    try:
        if snapshot.exists:
            reference.update(fields, option=client.write_option(last_update_time=snapshot.update_time))
        else:
            reference.create(fields)
    except (FailedPrecondition, AlreadyExists, NotFound):
        raise SystemExit('the epoch changed since it was read (another operator?); re-read status and retry')


def _seq_of(snapshot) -> int | None:
    seq = (snapshot.to_dict() or {}).get('seq') if snapshot.exists else None
    return seq if type(seq) is int and seq >= 0 else None


# --- drain ------------------------------------------------------------------------------------
@dataclass
class Options:
    legacy_digests: frozenset[str] = frozenset()
    converge_timeout: float = 600.0
    poll_seconds: float = 15.0


def _wait_converged(fleet: Fleet, clock: Clock, freeze_seq: int, written_at: float, options: Options) -> dict:
    deadline = clock.now() + options.converge_timeout
    bound = written_at + CONVERGENCE_BOUND_SECONDS + CLOCK_SKEW_SECONDS
    while True:
        now = clock.now()
        seen = fleet.epoch_seen()
        census = reconcile(fleet, seen, written_at, options.legacy_digests)
        blocking = census.blocking + converged(seen, freeze_seq, now)
        if now >= bound and not blocking:
            return {'converged_at': now, 'processes': census.processes, 'legacy': census.legacy}
        if now >= deadline:
            raise DrainBlocked('convergence not verified', blocking or [f'bound at {bound:.0f}'])
        clock.sleep(options.poll_seconds)


class DrainBlocked(Exception):
    def __init__(self, what: str, details: list[str]):
        super().__init__(what)
        self.details = details


def _drain(fleet: Fleet, clock: Clock, start: float, below_seq: int | None, options: Options) -> dict:
    """Transactions: always the full server lifetime after ``start``. External: verified zero, capped."""
    txn_until = start + TXN_DRAIN_SECONDS
    external_until = start + external_drain_cap()
    first = fleet.inflight()
    result = {
        'txn_open_at_start': open_attempts(first, 'txn', below_seq, start - 1e9),
        'external_open_at_start': open_attempts(first, 'external', below_seq, start - 1e9),
        'external_max_open': 0.0,
        'external_cap_seconds': external_drain_cap(),
        'external_timeouts': {name: list(value) for name, value in external_call_timeouts().items()},
    }
    result['external_max_open'] = result['external_open_at_start']
    external_done = None
    while True:
        now = clock.now()
        if external_done is None:
            samples = fleet.inflight()
            census = reconcile(fleet, samples, start, options.legacy_digests)
            open_now = open_attempts(samples, 'external', below_seq, start)
            result['external_max_open'] = max(result['external_max_open'], open_now)
            if census.ok and open_now == 0:
                external_done = now
            elif now >= external_until:
                raise DrainBlocked(
                    'external requests not drained within the longest client timeout',
                    census.blocking or [f'{open_now:.0f} external attempts still open'],
                )
        if external_done is not None and now >= txn_until:
            result.update({'external_drained_at': external_done, 'txn_drained_at': now})
            return result
        clock.sleep(min(options.poll_seconds, max(0.0, txn_until - now)) or options.poll_seconds)


def verify_modes_off(fleet: Fleet) -> list[str]:
    on = []
    for revision in fleet.revisions():
        for name in MODE_SWITCHES:
            if not switch_off(name, revision.env):
                on.append(f'{revision.service}/{revision.revision}: {name}={revision.env.get(name)!r}')
    for pod in fleet.pods():
        for name in MODE_SWITCHES:
            if not switch_off(name, pod.env):
                on.append(f'{pod.workload}/{pod.name}: {name}={pod.env.get(name)!r}')
    return on


# L1 (the live privacy lease, PR #27158) answers listen and pusher upload checks from
# cached authority under the same epoch document. #27158 exports no series counting
# the uploads admitted from its lease that are still running (its
# privacy_global_epoch_reuse_allowed_until_seconds bounds acceptance, not in-flight
# work), so this drain cannot cover them. Until it does, a console edit proceeds only
# while LIVE_PRIVACY_LEASE is off or shadow (the live check decides) on every pod and
# revision; on, or a value the spec cannot show, refuses. Missing telemetry never counts.
LIVE_LEASE_SWITCH = 'LIVE_PRIVACY_LEASE'
LIVE_LEASE_NOT_SERVING = frozenset({'', 'off', 'shadow'})


def live_lease_may_serve(fleet: Fleet) -> list[str]:
    """Processes where L1 may serve uploads from its lease (no in-flight series to drain them)."""
    found = []
    places = [(f'{r.service}/{r.revision}', r.env) for r in fleet.revisions()]
    places += [(f'{p.workload}/{p.name}', p.env) for p in fleet.pods()]
    for where, env in places:
        if LIVE_LEASE_SWITCH not in env:
            continue  # unset is off
        raw = env[LIVE_LEASE_SWITCH]
        if raw is None or raw.strip().lower() not in LIVE_LEASE_NOT_SERVING:
            found.append(f'{where}: {LIVE_LEASE_SWITCH}={raw!r}')
    return found


# --- actions -----------------------------------------------------------------------------------
ACTIONS = ('status', 'provision', 'freeze', 'unfreeze', 'restore-prepare', 'restore-finish')


def run(
    client,
    action: str,
    reason: str,
    apply: bool,
    *,
    fleet: Fleet | None = None,
    clock: Clock | None = None,
    receipts: Receipts | None = None,
    options: Options | None = None,
) -> dict:
    """Returns what was (or, without apply, would be) done; never prints the epoch value."""
    clock = clock or WallClock()
    options = options or Options()
    if action == 'status':
        return status(client)
    if action not in ACTIONS:
        raise SystemExit(f'unknown action {action}')
    if not reason.strip():
        raise SystemExit('--reason is required')
    if receipts is None:
        raise SystemExit('--receipt-log is required')
    plan: dict = {'action': action, 'applied': False}
    if not apply and action != 'restore-prepare':
        return plan
    if fleet is None:
        if action != 'provision':
            raise SystemExit(f'{action} needs fleet readers')
        fleet = _NoFleet()
    reference = _reference(client)
    snapshot = reference.get()
    seq = _seq_of(snapshot)
    frozen = (snapshot.to_dict() or {}).get('frozen') if snapshot.exists else None

    def receipt(**fields) -> dict:
        entry = {'action': action, 'reason': reason, 'at': clock.now(), **fields}
        receipts.append(entry)
        return entry

    if action == 'provision':
        if snapshot.exists:
            raise SystemExit('epoch already exists; use freeze and unfreeze to change it')
        new_seq = max(receipts.max_seq(), _server_ms(snapshot)) + 1
        _write(client, snapshot, {'value': new_value(), 'seq': new_seq, 'frozen': False, 'reason': reason})
        receipt(seq=new_seq, frozen=False)
        return {**plan, 'applied': True, 'seq': new_seq}

    if action == 'freeze':
        if seq is None or frozen is not False:
            raise SystemExit('freeze needs a provisioned, unfrozen epoch with a seq')
        lease = live_lease_may_serve(fleet)
        if lease:
            raise SystemExit(f'L1 may serve uploads this drain cannot count; set it off or shadow first: {lease}')
        freeze_seq = max(seq, receipts.max_seq()) + 1
        _write(client, snapshot, {'value': new_value(), 'seq': freeze_seq, 'frozen': True, 'reason': reason})
        written_at = clock.now()
        receipt(seq=freeze_seq, frozen=True, stage='written')
        try:
            convergence = _wait_converged(fleet, clock, freeze_seq, written_at, options)
            drained = _drain(fleet, clock, convergence['converged_at'], freeze_seq, options)
            lease = live_lease_may_serve(fleet)
            if lease:
                raise DrainBlocked('L1 was turned on during the drain', lease)
        except DrainBlocked as blocked:
            receipt(seq=freeze_seq, frozen=True, stage='blocked', blocked=str(blocked), details=blocked.details)
            raise SystemExit(f'FREEZE KEPT, DO NOT EDIT: {blocked}: {blocked.details}')
        entry = receipt(seq=freeze_seq, frozen=True, stage='drained', **convergence, **drained)
        return {**plan, 'applied': True, 'seq': freeze_seq, 'receipt': entry, 'next': 'edit, then unfreeze'}

    if action == 'unfreeze':
        last = receipts.last('freeze')
        if seq is None or frozen is not True or last is None or last.get('seq') != seq:
            raise SystemExit('unfreeze needs the frozen epoch this receipt log froze')
        new_seq = seq + 1
        _write(client, snapshot, {'value': new_value(), 'seq': new_seq, 'frozen': False, 'reason': reason})
        receipt(seq=new_seq, frozen=False)
        return {**plan, 'applied': True, 'seq': new_seq}

    if action == 'restore-prepare':
        on = verify_modes_off(fleet)
        if on:
            raise SystemExit(f'modes are not off everywhere: {on}')
        if not apply:
            return {**plan, 'modes_off': True}
        verified_at = clock.now()
        try:
            drained = _drain(fleet, clock, verified_at, None, options)
        except DrainBlocked as blocked:
            receipt(seq=seq, stage='blocked', blocked=str(blocked), details=blocked.details)
            raise SystemExit(f'DO NOT RESTORE: {blocked}: {blocked.details}')
        on = verify_modes_off(fleet)
        if on:
            raise SystemExit(f'a mode came back on during the drain: {on}')
        entry = receipt(seq=seq, stage='drained', verified_at=verified_at, **drained)
        return {**plan, 'applied': True, 'receipt': entry, 'next': 'restore, then restore-finish'}

    # restore-finish
    prepared = receipts.last('restore-prepare')
    if prepared is None or prepared.get('stage') != 'drained':
        raise SystemExit('restore-finish needs a drained restore-prepare in this receipt log')
    on = verify_modes_off(fleet)
    if on:
        raise SystemExit(f'modes must stay off until the fresh epoch is verified: {on}')
    new_seq = max(receipts.max_seq(), seq or 0, _server_ms(snapshot)) + 1
    value = new_value()
    _write(client, snapshot, {'value': value, 'seq': new_seq, 'frozen': False, 'reason': reason})
    back = reference.get().to_dict() or {}
    if back.get('seq') != new_seq or back.get('value') != value or back.get('frozen') is not False:
        raise SystemExit('read-back does not match the fresh epoch; keep the modes off')
    receipt(seq=new_seq, frozen=False, restored_seq=seq)
    return {**plan, 'applied': True, 'seq': new_seq, 'next': 'turn BPP_CERT_MODE and LIVE_PRIVACY_LEASE back on'}


# --- production readers (read-only) ------------------------------------------------------------
def participating_services(environment: str = 'prod') -> list[str]:
    import yaml

    data = yaml.safe_load((Path(__file__).resolve().parents[1] / 'deploy' / 'runtime_env.yaml').read_text())
    services = data['environments'][environment]['cloud_run']['services']
    return sorted(name for name, spec in services.items() if 'BPP_CERT_MODE' in (spec or {}).get('env', {}))


class GcpFleet:
    """GMP PromQL, `gcloud run revisions describe` and `kubectl get pods`; all reads."""

    def __init__(self, project: str, region: str, services: list[str], namespace: str, workloads: list[str]):
        self.project, self.region, self.services = project, region, services
        self.namespace, self.workloads = namespace, workloads

    def _query(self, promql: str) -> list[dict]:
        import google.auth
        from google.auth.transport.requests import AuthorizedSession

        credentials, _ = google.auth.default(scopes=['https://www.googleapis.com/auth/monitoring.read'])
        url = f'https://monitoring.googleapis.com/v1/projects/{self.project}/location/global/prometheus/api/v1/query'
        response = AuthorizedSession(credentials).get(url, params={'query': promql}, timeout=30)
        response.raise_for_status()
        return response.json()['data']['result']

    def _samples(self, name: str) -> list[Sample]:
        values = {tuple(sorted(r['metric'].items())): float(r['value'][1]) for r in self._query(name)}
        times = {tuple(sorted(r['metric'].items())): float(r['value'][1]) for r in self._query(f'timestamp({name})')}
        out = []
        for key, at in times.items():
            labels = dict(key)
            value = values.get(tuple(sorted({**labels, '__name__': name}.items())), values.get(key))
            if value is not None:
                out.append(Sample(labels, value, at))
        return out

    def epoch_seen(self) -> list[Sample]:
        return self._samples('bpp_global_epoch_seen')

    def inflight(self) -> list[Sample]:
        return self._samples('bpp_cert_inflight')

    def revisions(self) -> list[Revision]:
        rows = self._query(
            'sum by (service_name, revision_name) (max_over_time('
            'run_googleapis_com:container_instance_count{monitored_resource="cloud_run_revision"}[5m]))'
        )
        out = []
        for row in rows:
            service, revision = row['metric'].get('service_name'), row['metric'].get('revision_name')
            instances = int(float(row['value'][1]))
            if service not in self.services or instances <= 0:
                continue
            described = json.loads(
                subprocess.run(
                    [
                        'gcloud',
                        'run',
                        'revisions',
                        'describe',
                        revision,
                        f'--region={self.region}',
                        f'--project={self.project}',
                        '--format=json',
                    ],
                    check=True,
                    capture_output=True,
                    text=True,
                    timeout=60,
                ).stdout
            )
            container = described['spec']['containers'][0]
            env = {item['name']: item.get('value') for item in container.get('env', [])}
            out.append(Revision(service, revision, instances, env, described.get('status', {}).get('imageDigest', '')))
        return out

    def pods(self) -> list[Pod]:
        selector = f'app.kubernetes.io/name in ({",".join(self.workloads)})'
        listed = json.loads(
            subprocess.run(
                ['kubectl', 'get', 'pods', '-n', self.namespace, '-l', selector, '-o', 'json'],
                check=True,
                capture_output=True,
                text=True,
                timeout=60,
            ).stdout
        )
        out = []
        for item in listed['items']:
            if item.get('status', {}).get('phase') != 'Running':
                continue
            container = item['spec']['containers'][0]
            env = {entry['name']: entry.get('value') for entry in container.get('env', [])}
            statuses = item['status'].get('containerStatuses') or [{}]
            out.append(
                Pod(
                    item['metadata']['labels'].get('app.kubernetes.io/name', ''),
                    item['metadata']['name'],
                    env,
                    statuses[0].get('imageID', '').rsplit('@', 1)[-1],
                )
            )
        return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('action', choices=ACTIONS)
    parser.add_argument('--reason', default='')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--project', default=None)
    parser.add_argument('--region', default='us-central1')
    parser.add_argument('--namespace', default='prod-omi-backend')
    parser.add_argument('--workload', action='append', default=None)
    parser.add_argument(
        '--receipt-log',
        default=os.path.expanduser('~/.local/state/omi/bpp_cert_epoch_receipts.jsonl'),
        help='this operator receipt log; restore-finish writes a seq above every seq in it',
    )
    parser.add_argument(
        '--legacy-digest',
        action='append',
        default=[],
        help='image digest acknowledged as built before the certificate code (reports no telemetry)',
    )
    parser.add_argument('--converge-timeout', type=float, default=600.0)
    args = parser.parse_args(argv)
    project = resolve_operator_project(args.project)
    client = firestore.Client(project=project, database=operator_firestore_database(project))
    fleet = GcpFleet(
        project or client.project,
        args.region,
        participating_services(),
        args.namespace,
        args.workload or ['backend-listen', 'pusher', 'batch-pipeline-worker'],
    )
    result = run(
        client,
        args.action,
        args.reason,
        args.apply,
        fleet=fleet,
        receipts=Receipts(Path(args.receipt_log)),
        options=Options(frozenset(args.legacy_digest), args.converge_timeout),
    )
    print(json.dumps(result, sort_keys=True, default=str))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
