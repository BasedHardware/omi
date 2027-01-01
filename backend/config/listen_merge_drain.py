"""Validate Release's reviewed Listen drain evidence offline and at merge admission."""

import argparse
import json
import logging
import re
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from config.audio_outbox import enabled as durable_outbox

RECEIPT = Path(__file__).with_suffix('.json')


def _inventory(data, name):
    values = data.get(name)
    if (
        not isinstance(values, list)
        or any(not isinstance(item, str) or not item.strip() for item in values)
        or len(set(values)) != len(values)
    ):
        raise ValueError(f'incomplete or duplicate {name} inventory')
    return set(values)


def _instant(data, name):
    value = data.get(name)
    if not isinstance(value, str):
        raise ValueError(f'missing {name}')
    try:
        instant = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError(f'invalid {name}') from None
    if instant.tzinfo is None:
        raise ValueError(f'unknown timezone for {name}')
    return instant


def _evidence(data, key):
    if not isinstance(data.get(key), str) or not data[key].strip():
        raise ValueError(f'missing Release evidence for {key}')


def _verify_scan(scan, scope, settled):
    if not isinstance(scan, dict) or scan.get('scope') != scope or scan.get('complete') is not True:
        raise ValueError(f'incomplete {scope} inventory')
    if _instant(scan, 'started_at') <= settled:
        raise ValueError(f'{scope} inventory predates storage drain')
    for key in ('examined', 'matched', 'recovered', 'explained'):
        if type(scan.get(key)) is not int or scan[key] < 0:
            raise ValueError(f'invalid {scope} {key}')
    if scan['examined'] != scan['matched'] + scan['recovered'] + scan['explained']:
        raise ValueError(f'unreconciled {scope} inventory')
    if scan['examined'] != scan['matched']:
        _evidence(scan, 'dispositions_ref')


def verify(data, database: str) -> None:
    """Require independent inventories and terminal storage accounting for the same data plane."""
    if (
        not isinstance(data, dict)
        or data.get('database') != database
        or not re.fullmatch(r'projects/[^/]+/databases/[^/]+', database)
    ):
        raise ValueError('missing or mismatched Firestore database')
    for key in ('inventory_ref', 'termination_ref', 'storage_drain_ref', 'uploads_ref'):
        _evidence(data, key)
    serving = _inventory(data, 'serving')
    if not serving or serving != _inventory(data, 'registered'):
        raise ValueError('unverified serving writer paths')
    for role in ('listen', 'pusher'):
        if not any(item.startswith(role + ':') and item.partition(':')[2].strip() for item in serving):
            raise ValueError(f'missing {role} coverage')
    legacy = _inventory(data, 'legacy')
    if not legacy or legacy != _inventory(data, 'terminated') or legacy & serving:
        raise ValueError('legacy writer termination incomplete')
    for key in ('unknown_writers', 'open_holds', 'unresolved_uploads'):
        if type(data.get(key)) is not int or data[key] != 0:
            raise ValueError(f'unresolved or unknown {key}')
    # Exit alone cannot rule out an already dispatched object creation.
    settled = _instant(data, 'storage_settled_at')
    if settled < _instant(data, 'last_exit_at'):
        raise ValueError('storage drain predates last legacy exit')
    _verify_scan(data.get('regional'), 'all_regional_routes', settled)
    _verify_scan(data.get('private'), 'all_private_reservations_media_manifests', settled)


@lru_cache(maxsize=1)
def _verified(path: Path, database: str) -> bool:
    # The receipt ships with the image. No mutable runtime switch can bypass verification.
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        if data == {}:
            return False
        verify(data, database)
    except (OSError, ValueError) as error:
        logging.getLogger(__name__).warning('event=listen_merge_drain outcome=unverified reason=%s', error)
        return False
    return True


def verified(client) -> bool:
    database = getattr(client, '_database_string', None)
    return isinstance(database, str) and durable_outbox() and _verified(RECEIPT, database)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('receipt', type=Path)
    parser.add_argument('--database', required=True)
    args = parser.parse_args()
    try:
        verify(json.loads(args.receipt.read_text(encoding='utf-8')), args.database)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print('Listen drain evidence reconciles. Release must verify the referenced records before activation.')
