#!/usr/bin/env python3
"""Replay Stripe's events for Superwall-sold subscriptions into Superwall's custom store.

    python scripts/superwall_revenue_backfill.py --since 2026-12-09T00:00:00Z            # dry run
    python scripts/superwall_revenue_backfill.py --since 2026-12-09T00:00:00Z --apply
    python scripts/superwall_revenue_backfill.py --since ... --adopt-layer --write-marker --apply

Two jobs, one builder (``utils.superwall_revenue.build_events``, the webhook's own):

- Repair: resend what the live reporter could not deliver. Event ids derive from Stripe's event
  ids, so replaying a window Superwall already has changes nothing.
- The gap before the marker existed: ``--adopt-layer`` also takes subscriptions created in the
  window by accounts the Superwall paywall layer reserves today. ``--write-marker`` then writes
  the marker onto those subscriptions (a Stripe metadata write, with ``--apply`` only) so the
  webhook reports their renewals and cancellations from then on. Without it their later events
  are never reported. Adoption is wider than the checkout marker: a subscription does not record
  the phone platform or the paywall that sold it, so this takes every subscription of a reserved
  account, Android, web and native-paywall sales included. Use it only for a window in which
  every sale of those accounts was a Superwall sale, and read the dry run first.

Reads ``STRIPE_API_KEY`` and, to send, ``SUPERWALL_CUSTOM_STORE_API_KEY`` from the environment;
``--adopt-layer`` needs read access to the flag store (``OMI_FLAGS_FIRESTORE_PROJECT``). Dry run
is the default and sends nothing. The Stripe key's mode decides sandbox or production: a test
key replays test-mode events as ``sandbox``. Live events need ``--production`` as well, because
the first accepted production event starts the store's ``reporting_since`` at that moment. After
a production backfill move it back to ``--since`` (Superwall dashboard, or
``PATCH /v2/projects/<project>/custom-stores/<store>`` with ``reporting_since``), or charts
ignore the older events.

Stripe keeps events for 30 days; an older window cannot be replayed with this script. Full
refunds are read from Stripe's event log even though the webhook endpoint does not receive
``charge.refunded``.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import stripe  # noqa: E402

from utils import omi_flags, superwall_revenue  # noqa: E402

BATCH = 100
MAX_WINDOW_DAYS = 30


def parse_time(value: str) -> int:
    if value.isdecimal():
        return int(value)
    moment = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if moment.tzinfo is None:
        raise argparse.ArgumentTypeError('give a time zone, for example 2026-12-09T00:00:00Z')
    return int(moment.timestamp())


def redact(uid: str) -> str:
    return 'uid#' + hashlib.sha256(uid.encode()).hexdigest()[:10]


def describe(event: dict[str, Any]) -> str:
    price = event.get('price')
    money = f"{price['amount']} {price['currency']}" if price else '-'
    flags = ' '.join(
        part
        for part in (
            'trial_conversion' if event.get('is_trial_conversion') else '',
            'attributed' if event.get('custom_transaction_id') else '',
            event.get('cancel_reason') or '',
        )
        if part
    )
    return (
        f"{event['occurred_at']} {event['environment']:<10} {event['type']:<16} {event['product_id']:<16} "
        f"{event['period_type']:<6} {money:<14} {redact(event['app_user_id'])} {event['event_id']} {flags}"
    ).rstrip()


def stripe_events(since: int, until: int) -> list[dict[str, Any]]:
    """Every reportable Stripe event in the window, oldest first."""
    listing = stripe.Event.list(
        types=sorted(superwall_revenue.REPORTED_STRIPE_EVENTS), created={'gte': since, 'lte': until}, limit=100
    )
    events = [event.to_dict_recursive() for event in listing.auto_paging_iter()]
    events.sort(key=lambda event: (event.get('created') or 0, event.get('id') or ''))
    return events


def adopted_subscriptions(since: int, until: int) -> dict[str, dict[str, Any]]:
    """Unmarked subscriptions created in the window by accounts in the Superwall paywall layer."""
    adopted = {}
    listing = stripe.Subscription.list(created={'gte': since, 'lte': until}, status='all', limit=100)
    for subscription in listing.auto_paging_iter():
        metadata = subscription.get('metadata') or {}
        uid = metadata.get('uid')
        if metadata.get('app_id') or not uid or metadata.get(superwall_revenue.MARKER_KEY):
            continue
        if omi_flags.in_superwall_paywall_layer(uid):
            adopted[subscription['id']] = subscription.to_dict_recursive()
    return adopted


def event_subscription_id(event: dict[str, Any]) -> str | None:
    obj = (event.get('data') or {}).get('object') or {}
    if event.get('type') in superwall_revenue.SUBSCRIPTION_EVENTS:
        return obj.get('id')
    return superwall_revenue.needs(event)[1]


def build(events: Iterable[dict[str, Any]], adopted: dict[str, dict[str, Any]], skipped: Counter) -> list[dict]:
    built: list[dict[str, Any]] = []
    for event in events:
        is_adopted = event_subscription_id(event) in adopted
        is_refund = event.get('type') == superwall_revenue.CHARGE_REFUNDED
        if not is_adopted and not superwall_revenue.is_candidate(event):
            continue
        subscription, invoice = superwall_revenue.read_stripe_context(event, adopted=is_adopted)
        if is_refund and invoice is not None and not is_adopted:
            # A refund names its subscription only through the invoice just read.
            subscription_id = superwall_revenue.invoice_subscription_id(invoice)
            is_adopted = subscription_id is not None and subscription_id in adopted
            if subscription_id is not None and is_adopted and subscription is None:
                subscription = adopted[subscription_id]
        result = superwall_revenue.build_events(event, subscription=subscription, invoice=invoice, adopted=is_adopted)
        if result.skipped:
            skipped[result.skipped] += 1
        built.extend(result.events)
    return built


async def send(events: list[dict[str, Any]]) -> Counter:
    totals: Counter = Counter()
    for offset in range(0, len(events), BATCH):
        totals.update(await superwall_revenue.post_events(events[offset : offset + BATCH]))
    return totals


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--since', required=True, type=parse_time, help='ISO 8601 with zone, or unix seconds')
    parser.add_argument('--until', type=parse_time, help='default: now')
    parser.add_argument('--apply', action='store_true', help='send to Superwall (default: dry run)')
    parser.add_argument('--production', action='store_true', help='required with --apply for live-mode events')
    parser.add_argument('--adopt-layer', action='store_true', help='include pre-marker subscriptions of layer accounts')
    parser.add_argument('--write-marker', action='store_true', help='with --adopt-layer --apply: mark them in Stripe')
    parser.add_argument('--json', action='store_true', help='print the exact request body (it contains account ids)')
    args = parser.parse_args(argv)

    now = int(datetime.now(timezone.utc).timestamp())
    until = args.until or now
    if until <= args.since:
        parser.error('--until must be after --since')
    if now - args.since > MAX_WINDOW_DAYS * 86400:
        parser.error(f'Stripe keeps events for {MAX_WINDOW_DAYS} days; --since is older than that')
    if args.write_marker and not (args.adopt_layer and args.apply):
        parser.error('--write-marker needs --adopt-layer and --apply')
    if args.json and args.apply:
        parser.error('--json is a dry-run output')
    if not os.getenv('STRIPE_API_KEY'):
        parser.error('set STRIPE_API_KEY')
    if args.apply and not os.getenv(superwall_revenue.API_KEY_ENV):
        parser.error(f'set {superwall_revenue.API_KEY_ENV}')
    stripe.api_key = os.environ['STRIPE_API_KEY']

    adopted = adopted_subscriptions(args.since, until) if args.adopt_layer else {}
    skipped: Counter = Counter()
    events = build(stripe_events(args.since, until), adopted, skipped)
    live = [event for event in events if event['environment'] == 'production']

    if args.json:
        print(json.dumps({'events': events}, indent=2))
        return 0
    for event in events:
        print(describe(event))
    by_type = Counter(event['type'] for event in events)
    print(f'\n{len(events)} event(s): ' + ', '.join(f'{kind}={count}' for kind, count in sorted(by_type.items())))
    if adopted:
        print(f'{len(adopted)} pre-marker subscription(s) adopted from the layer')
    if skipped:
        print('built nothing: ' + ', '.join(f'{reason}={count}' for reason, count in sorted(skipped.items())))

    if not args.apply:
        print('dry run: nothing sent. Pass --apply to send.')
        return 0
    if live and not args.production:
        print('live-mode events found: pass --production to send them (see reporting_since in --help).')
        return 2
    totals = asyncio.run(send(events)) if events else Counter()
    print(f"sent to {superwall_revenue.events_url()}: accepted={totals['accepted']} rejected={totals['rejected']}")
    if totals['rejected']:
        return 1
    if args.write_marker:
        for subscription_id in adopted:
            stripe.Subscription.modify(
                subscription_id, metadata={superwall_revenue.MARKER_KEY: superwall_revenue.MARKER_VALUE}
            )
        print(f'marked {len(adopted)} subscription(s) in Stripe')
    if live:
        since = datetime.fromtimestamp(args.since, timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        print(f'production events sent: check reporting_since is not later than {since}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
