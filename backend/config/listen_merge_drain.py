"""Validate Release's reviewed Listen drain evidence offline and at merge admission."""

import argparse
import json
import logging
import re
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


def verify(data, database: str) -> None:
    """Require independent inventories and terminal storage accounting for the same data plane."""
    if (
        not isinstance(data, dict)
        or data.get('database') != database
        or not re.fullmatch(r'projects/[^/]+/databases/[^/]+', database)
    ):
        raise ValueError('missing or mismatched Firestore database')
    for key in ('inventory_ref', 'termination_ref', 'uploads_ref'):
        if not isinstance(data.get(key), str) or not data[key].strip():
            raise ValueError(f'missing Release evidence for {key}')
    serving = _inventory(data, 'serving')
    if not serving or serving != _inventory(data, 'registered'):
        raise ValueError('unverified serving writer paths')
    legacy = _inventory(data, 'legacy')
    if not legacy or legacy != _inventory(data, 'terminated') or legacy & serving:
        raise ValueError('legacy writer termination incomplete')
    for key in ('unknown_writers', 'open_holds', 'unresolved_uploads'):
        if type(data.get(key)) is not int or data[key] != 0:
            raise ValueError(f'unresolved or unknown {key}')
    for destination in ('private', 'regional'):
        counts = data.get(destination)
        if not isinstance(counts, dict) or set(counts) != legacy:
            raise ValueError(f'incomplete {destination} writer coverage')
        for totals in counts.values():
            if (
                not isinstance(totals, dict)
                or type(totals.get('submitted')) is not int
                or type(totals.get('terminal')) is not int
                or totals['submitted'] < 0
                or totals['submitted'] != totals['terminal']
            ):
                raise ValueError(f'unsettled {destination} uploads')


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
