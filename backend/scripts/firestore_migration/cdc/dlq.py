"""Drain the trigger's dead-letter subscription: copy and log each event, then ack it.

An event reaches the DLQ only after every delivery failed, for example a transient
copy failure while the BigQuery log was also down. Such a path may be missing from
the change log, so reconcile alone would not cover it. Run this until it reports 0
messages before the final reconcile.

Eventarc's Pub/Sub binding carries the CloudEvent attributes on each message
(``ce-document``/``ce-subject``, ``ce-time``, ``ce-source``); the push endpoint turns
the same attributes into the ``ce-*`` headers the worker reads.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Sequence

from .changelog import LogRow, parse_time, rfc3339
from .docio import Copier
from .paths import event_database, event_document_path

PULL_BATCH = 500


@dataclass
class ReplayResult:
    pulled: int = 0
    copied: int = 0
    failed: int = 0
    ignored: int = 0
    unparseable: int = 0


def event_headers(attributes: Mapping[str, str]) -> dict[str, str]:
    """Message attributes as ce-* headers, whether or not they carry the ce- prefix."""
    return {(k if k.lower().startswith('ce-') else f'ce-{k}'): v for k, v in attributes.items()}


def replay_dlq(
    session: Any,
    subscription: str,
    copier: Copier,
    append_rows: Callable[[Sequence[LogRow]], None],
    now: Callable[[], dt.datetime] = lambda: dt.datetime.now(dt.timezone.utc),
    max_batches: int = 10_000,
) -> ReplayResult:
    """Pull, copy-latest, log, ack, until the subscription is empty.

    A message is acked only after its log row is stored. A message whose copy
    still fails is logged as ``failed`` (so reconcile retries it) and acked.
    """
    url = f'https://pubsub.googleapis.com/v1/{subscription}'
    result = ReplayResult()
    for _ in range(max_batches):
        r = session.post(f'{url}:pull', json={'maxMessages': PULL_BATCH}, timeout=60)
        if r.status_code != 200:
            raise RuntimeError(f'pull: {r.status_code} {r.text[:300]}')
        received = r.json().get('receivedMessages', [])
        if not received:
            return result
        result.pulled += len(received)
        ack_ids: list[str] = []
        events: list[tuple[str, str, dt.datetime, str]] = []  # ack_id, path, event_time, event_id
        for item in received:
            message = item.get('message', {})
            headers = event_headers(message.get('attributes', {}))
            try:
                path = event_document_path(headers)
            except ValueError:
                result.unparseable += 1
                continue  # left unacked: it stays in the DLQ for a human to inspect
            db = event_database(headers)
            if db is not None and db != copier.source:
                result.ignored += 1
                ack_ids.append(item['ackId'])
                continue
            stamp = headers.get('ce-time') or message.get('publishTime')
            try:
                event_time = parse_time(stamp) if stamp else now()
            except ValueError:
                event_time = now()
            events.append((item['ackId'], path, event_time, headers.get('ce-id') or message.get('messageId', '')))
        if events:
            copy = copier.copy_paths([path for _, path, _, _ in events])
            rows = []
            for ack_id, path, event_time, event_id in events:
                detail = copy.failed.get(path) or copy.transient.get(path)
                outcome = 'failed' if detail else 'replayed'
                result.failed += bool(detail)
                result.copied += not detail
                # A failed replay is logged at the replay time, not the original event time: reconcile selects
                # paths by event_time window (the cutover runs `reconcile --since 2h`), and an acked DLQ event
                # older than that window would otherwise never be retried.
                stamp = now()
                rows.append(
                    LogRow(
                        path=path,
                        event_time=stamp if detail else event_time,
                        logged_at=stamp,
                        source_db=copier.source.name,
                        target_db=copier.target.name,
                        outcome=outcome,
                        event_id=event_id,
                        detail=(f'dlq-replay: {detail} (event_time {rfc3339(event_time)})' if detail else 'dlq-replay'),
                    )
                )
                ack_ids.append(ack_id)
            append_rows(rows)  # raises before any ack if the log is down
        if ack_ids:
            r = session.post(f'{url}:acknowledge', json={'ackIds': ack_ids}, timeout=60)
            if r.status_code != 200:
                raise RuntimeError(f'acknowledge: {r.status_code} {r.text[:300]}')
    raise RuntimeError('dlq replay did not drain within max_batches')
