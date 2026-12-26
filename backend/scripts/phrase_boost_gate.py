"""SCA-10327. Aggregate-only evidence for the one-pod Parakeet gate."""

from collections import Counter
import math
from urllib.parse import urlencode

from prometheus_client.parser import text_string_to_metric_families

from scripts.integration_canary_metrics import PROJECT, Transport, require

CAP = 4 * 3600
ASR = 'omi_batch_asr_'
BOOST = ASR + 'phrase_boost_'
REQUESTS = 'omi_batch_pipeline_phrase_boost_requests_total'
VOCAB = 'omi_batch_pipeline_admission_vocabulary'


def worker(page, processes, boosted):
    """Read the supervisor once. Check every child, including idle children."""
    totals = Counter()
    seen = set()
    for family in text_string_to_metric_families(page):
        for sample in family.samples:
            name, labels, value = sample.name, sample.labels, sample.value
            if name.startswith(BOOST):
                key = name[len(BOOST) :]
                if key == 'active':
                    require(value == int(boosted), 'wrong_decoder')
                elif key in ('reallocations_total', 'owner_mismatches_total'):
                    require(value == 0, key)
                elif key == 'lookups_total':
                    outcome = labels['outcome']
                    if outcome in ('hit', 'miss', 'failed'):
                        require(boosted or value == 0, 'control_lookup')
                        totals[outcome] += value
                seen.add((labels.get('worker_process', '0'), key))
            elif name == REQUESTS:
                require(boosted or value == 0, 'control_vocabulary_request')
                totals['requests'] += value
                seen.add((labels.get('worker_process', '0'), 'requests'))
            elif labels.get('stage') == 'primary':
                if name == ASR + 'windows_total':
                    totals['windows'] += value
                    if labels['timing'] != 'cuda':
                        totals['untimed'] += value
                    if labels['outcome'] == 'unknown':
                        totals['failures'] += value
                elif name in (ASR + 'gpu_seconds_total', ASR + 'audio_seconds_total'):
                    totals[name[len(ASR) : -6]] += value
            elif (
                name == 'omi_batch_pipeline_correctness_transitions_total'
                and labels.get('event') == 'empty_asr_attempt'
            ):
                totals['empty'] += value
                seen.add((labels.get('worker_process', '0'), 'empty'))
    for process in range(processes):
        for key in ('active', 'reallocations_total', 'owner_mismatches_total', 'requests', 'empty'):
            require((str(process), key) in seen, 'incomplete_worker_scrape')
    require(all(math.isfinite(x) and x >= 0 for x in totals.values()), 'invalid_counter')
    return totals


def server(elapsed):
    """Single GMP read. No load-to-read multiplier. Include failed loads and People reads."""
    selector = 'service_name="backend-integration"'
    window = f'[{int(elapsed)}s]'
    terms = []
    for key in ('loaded', 'failed', 'reads'):
        name = VOCAB + ('_reads_total' if key == 'reads' else '_total')
        labels = selector if key == 'reads' else f'{selector},outcome="{key}"'
        metric = f'{name}{{{labels}}}'
        # Integration scrapes every 120s. A stale range cannot clear a gate.
        query = f'sum(increase({metric}{window}) and (time() - timestamp({metric}) < 300))'
        terms.append(f'label_replace({query},"gate","{key}","","")')
    url = f'https://monitoring.googleapis.com/v1/projects/{PROJECT}/location/global/prometheus/api/v1/query?'
    doc = Transport().request('GET', url + urlencode({'query': ' or '.join(terms)})).doc
    require(doc['status'] == 'success' and not doc.get('warnings'), 'integration_scrape')
    result = {r['metric']['gate']: float(r['value'][1]) for r in doc['data']['result']}
    require(all(math.isfinite(x) and x >= 0 for x in result.values()), 'invalid_server_counter')
    return result


def decision(elapsed, canary, control, loads, *, duration=None):
    """Return a content-free reason. Only a short sample can extend beyond 15 min."""
    if elapsed >= CAP:
        return 'cutoff'
    if 'reads' in loads and loads['reads'] * 86400 > 3_000_000 * (duration or elapsed):
        return 'read_budget'
    attempts = loads.get('loaded', 0) + loads.get('failed', 0)
    if loads.get('failed', 0) > 0.05 * attempts:
        return 'failed_loads'
    sample = sum(canary[k] for k in ('hit', 'miss', 'failed'))
    if sample < 300:
        return 'sampling'
    if not canary['hit']:
        return 'no_hits'
    if canary['untimed'] or control['untimed']:
        return 'incomplete_gpu_timing'
    if all(arm[k] > 0 for arm in (canary, control) for k in ('gpu_seconds', 'audio_seconds', 'windows')):
        if canary['gpu_seconds'] * control['audio_seconds'] > 1.06 * control['gpu_seconds'] * canary['audio_seconds']:
            return 'gpu'
        for key in ('failures', 'empty'):
            if canary[key] * control['windows'] > control[key] * canary['windows']:
                return key
        if canary['requests'] and set(loads) == {'loaded', 'failed', 'reads'} and attempts and loads['reads']:
            return 'clean'
    return 'missing_evidence' if elapsed >= 900 else 'sampling'
