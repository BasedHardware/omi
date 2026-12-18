"""Exact second chance for paid outlines displaced from the encrypted builder list.

Only successful model calls get a digest. Displaced rows have no lines, growth or preview keys,
so even an older reader cannot use them as ordinary outlines. No process or cross-lease state.
"""

import hashlib
import json

from utils.conversations.v3 import context, metrics, outline

# Matches generated_route_overrides.yaml and models.py. Bump for route or parse contract changes.
CONTRACT = 'openai/gpt-6-luna/none/json_object/outline-v1'
LIMIT = 16
BYTE_LIMIT = 32 * 1024


def digest(uid, group, messages, policy, recordings):
    revisions = []
    for rid in dict.fromkeys(line['conversation_id'] for line in group['lines']):
        row = recordings.get(rid)
        if not row or row.get('deleted') or row.get('_v3_revision') is None:
            return None
        revisions.append((rid, row['_v3_revision'], row.get('sync_content_revision')))
    inputs = [
        uid,
        CONTRACT,
        context.CONTEXT_VERSION,
        policy,
        revisions,
        group['fingerprint'],
        group.get(outline.OUTLINE_LANGUAGE),
        messages,
    ]
    return hashlib.sha256(json.dumps(inputs, default=str, ensure_ascii=False).encode()).hexdigest()


def lookup(rows, key, messages):
    row = rows.get(key)
    metrics.safe_metric(lambda: metrics.OUTLINE_REPLAY.labels('hit' if row else 'miss').inc())
    if row:
        # Approximate text tokens only. Never send text, keys or owner labels to telemetry.
        chars = sum(len(text) for _, text in messages)
        metrics.safe_metric(lambda: metrics.OUTLINE_REPLAY_INPUT.inc((chars + 3) // 4))
        return row['entries']
    return None


def retain(previous, current):
    """Give current rows first claim on space. Only keep displaced paid results, newest first."""
    seen = {row.get('paid_digest') for row in current}
    remaining = BYTE_LIMIT
    kept = []
    for row in reversed(previous):
        key = row.get('paid_digest')
        if not key or key in seen or not row['entries'] or any(e.get('_outline_failed') for e in row['entries']):
            continue
        seen.add(key)
        item = {'fingerprint': 'replay:' + key, 'paid_digest': key, 'entries': row['entries'], 'replay_only': True}
        size = len(json.dumps(item, default=str)) + 2
        if size <= remaining:
            remaining -= size
            kept.append(item)
            if len(kept) == LIMIT:
                break
    return kept[::-1] + current
