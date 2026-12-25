#!/usr/bin/env python3
# LIFECYCLE: permanent
"""Fill ``shopify_omi_orders`` with the shop's last 12 months of orders (see ``utils/omi_buyers.py``).

The order webhooks keep the rows only while the hard/soft paywall test's rule payload says
``"buyers": "open"``. Run this right before the switch goes on, and once more right after it for the orders
in between. It is safe to run again at any time: a row changes only when Shopify's count is newer, and an
order refunded or cancelled since drops to 0.

Prints counts only, never an email, a name or an order. ``--dry-run`` reads Shopify and never opens
Firestore. The environment needs the shop's Admin API credentials (scope ``read_all_orders``, or Shopify
returns 60 days) and the backend's own ``ENCRYPTION_SECRET``: rows hashed with another key match nobody.

    WEB_ADMIN_SHOPIFY_STORE=... WEB_ADMIN_SHOPIFY_ACCESS_TOKEN=... ENCRYPTION_SECRET=... \\
      python scripts/backfill_omi_buyers.py --project based-hardware --dry-run
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

import httpx
from google.cloud import firestore

_BACKEND_ROOT = str(Path(__file__).resolve().parents[1])
if _BACKEND_ROOT not in sys.path:
    sys.path.insert(0, _BACKEND_ROOT)

from database import shopify_omi_orders as orders_db  # noqa: E402
from database.operator_firestore import operator_firestore_database, resolve_operator_project  # noqa: E402
from utils import omi_buyers  # noqa: E402

API_VERSION = '2025-10'
THROTTLE_RETRIES = 8
QUERY = '''
query ($cursor: String, $search: String!) {
  orders(first: %d, after: $cursor, query: $search, sortKey: CREATED_AT) {
    pageInfo { hasNextPage endCursor }
    nodes {
      legacyResourceId test createdAt cancelledAt displayFinancialStatus email customer { email }
      lineItems(first: 50) { nodes { sku currentQuantity product { legacyResourceId } } }
    }
  }
}
''' % orders_db.MAX_ROWS


def _page(client: httpx.Client, variables: dict[str, Any]) -> dict[str, Any]:
    for attempt in range(THROTTLE_RETRIES):
        response = client.post('/graphql.json', json={'query': QUERY, 'variables': variables})
        if response.status_code == 200:
            body = response.json()
            errors = body.get('errors') or []
            if not errors:
                return body['data']['orders']
            codes = {(error.get('extensions') or {}).get('code') for error in errors if isinstance(error, dict)}
            if codes != {'THROTTLED'}:
                raise SystemExit(f'Shopify refused the query: {sorted(str(code) for code in codes)}')
        elif response.status_code != 429 and response.status_code < 500:
            raise SystemExit(f'Shopify answered HTTP {response.status_code}')
        time.sleep(min(2.0 * (attempt + 1), 10.0))
    raise SystemExit('Shopify kept throttling; run it again')


def pages(client: httpx.Client, since: datetime) -> Iterator[tuple[datetime, list[dict[str, Any]]]]:
    """``(read at, orders)`` per page, oldest first. The time is taken before the read, so a refund that
    lands during it counts as newer."""
    # A date, not a time: Shopify reads the colons of an unquoted time as another search term and finds nothing.
    search = f'created_at:>={since.date().isoformat()}'
    cursor: Optional[str] = None
    while True:
        read_at = datetime.now(timezone.utc)
        page = _page(client, {'cursor': cursor, 'search': search})
        yield read_at, page['nodes']
        if not page['pageInfo']['hasNextPage']:
            return
        cursor = page['pageInfo']['endCursor']


def units_left(node: dict[str, Any]) -> int:
    """The same count ``omi_buyers.order_units`` makes from a webhook's order."""
    return omi_buyers.order_units(
        {
            'test': node['test'],
            'cancelled_at': node['cancelledAt'],
            'financial_status': (node['displayFinancialStatus'] or '').lower(),
            'line_items': [
                {
                    'sku': item['sku'],
                    'product_id': (item['product'] or {}).get('legacyResourceId'),
                    'current_quantity': item['currentQuantity'],
                }
                for item in node['lineItems']['nodes']
            ],
        }
    )


def backfill(client: httpx.Client, since: datetime, store: Any | None) -> Counter[str]:
    """Counts of what was read, and of rows changed in ``store`` (None is a dry run)."""
    counts: Counter[str] = Counter()
    buyers: set[str] = set()
    for read_at, nodes in pages(client, since):
        rows: list[orders_db.OmiOrder] = []
        for node in nodes:
            if not counts['orders read']:  # about 60 here means the token lacks read_all_orders
                counts['days covered'] = (read_at - datetime.fromisoformat(node['createdAt'])).days
            counts['orders read'] += 1
            units = units_left(node)
            email = (node['email'] or (node['customer'] or {}).get('email') or '').strip()
            if units and not email:
                counts['Omi orders without an email'] += 1
            if not email:
                continue
            buyer = omi_buyers.buyer_key(email)
            if units:
                counts['orders with an Omi left'] += 1
                buyers.add(buyer)
            rows.append(orders_db.OmiOrder(omi_buyers.order_key(node['legacyResourceId']), buyer, units, read_at))
        if store is not None:
            counts['rows changed'] += orders_db.record(rows, firestore_client=store)
    counts['buyers'] = len(buyers)
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--project', required=True, help='GCP project that owns the Firestore database')
    parser.add_argument('--days', type=int, default=365, help='how far back to read orders (default 365)')
    parser.add_argument('--dry-run', action='store_true', help='read Shopify and print counts; never open Firestore')
    args = parser.parse_args()

    since = datetime.now(timezone.utc) - timedelta(days=args.days)
    store = None
    if not args.dry_run:
        project = resolve_operator_project(args.project)
        store = firestore.Client(project=project, database=operator_firestore_database(project))
    shop = os.environ['WEB_ADMIN_SHOPIFY_STORE'].strip().removeprefix('https://').strip('/')
    with httpx.Client(
        base_url=f'https://{shop}/admin/api/{API_VERSION}',
        headers={'X-Shopify-Access-Token': os.environ['WEB_ADMIN_SHOPIFY_ACCESS_TOKEN'].strip()},
        timeout=60.0,
    ) as client:
        counts = backfill(client, since, store)
    for name, count in counts.items():
        print(f'{name}: {count}')
    print('dry run: nothing written' if args.dry_run else 'done')


if __name__ == '__main__':
    main()
