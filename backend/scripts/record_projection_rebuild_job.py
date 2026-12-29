#!/usr/bin/env python3
"""Scheduled projection repair, terminal-marker sweep and queue census."""

import json
import logging
import os
from pathlib import Path
import sys
import time

from prometheus_client import CollectorRegistry, start_http_server

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import batch_pipeline_projection_rebuild, record_seal_repair
from database._client import get_firestore_client
from models.playback_spans import DAMAGED
from omi_logging import configure_logging
from utils import record_projection_rebuild as projection
from utils.batch_pipeline.record_seal_budget import BudgetExhausted, SweepBudget

configure_logging('record-projection-rebuild', default_format='json')


def main(mode):
    logger = logging.getLogger('record-projection-rebuild')
    if not batch_pipeline_projection_rebuild.enabled():
        return
    if mode == 'sweep' and os.getenv('RECORD_PROJECTION_SWEEP_ENABLED') != 'true':
        return
    record_seal_repair.require_runtime()
    started = projection.billed_reads()
    report = {'event': 'record_projection_rebuild', 'mode': mode}
    try:
        if mode == 'consume':
            report.update(projection.run_job(seconds=34, standalone=True))
        else:
            budget = SweepBudget(80)
            with budget.interrupt_io():
                client = get_firestore_client()
                if mode == 'sweep':
                    projection.run_sweep(budget=budget, client=client, report=report)
                elif mode == 'census':
                    count = client.collection(projection.jobs.COLLECTION).count()
                    depth = count.get(timeout=budget.timeout(), retry=None)[0][0].value
                    projection.EXACT_DEPTH.set(depth)
                    report.update(outcome='ok', marker_count=depth)
                else:
                    raise ValueError('invalid projection maintenance job')
    except BudgetExhausted:
        report['outcome'] = 'budget_exhausted'
    except Exception as error:
        report.update(outcome='error', exception_type=type(error).__name__)
    report['document_reads'] = projection.billed_reads() - started
    logger.info('%s', json.dumps(report, sort_keys=True))
    registry = CollectorRegistry()
    if mode == 'consume':
        registry.register(projection.jobs.PACK_MISMATCH)
        registry.register(DAMAGED)
    if mode == 'consume' and 'gauges' in report:
        for metric in (
            projection.BACKLOG,
            projection.OLDEST,
            projection.AT_CAPACITY,
            projection.PRESSURE_BLOCKED,
            projection.READS,
            projection.DISPOSITIONS,
        ):
            registry.register(metric)
    elif mode == 'census' and report['outcome'] == 'ok':
        registry.register(projection.EXACT_DEPTH)
    if mode == 'sweep':
        for outcome, count in report.get('dispositions', {}).items():
            projection.DISPOSITIONS.labels(disposition=outcome).inc(count)
        registry.register(projection.DISPOSITIONS)
    start_http_server(9090, registry=registry)
    # Retain the completed observation for a 15-second GMP scrape.
    time.sleep(18)
    return int(report['outcome'] == 'error')


if __name__ == '__main__':
    sys.exit(main(sys.argv[1]))
