"""One-time: delete the tokens left behind by the retired X sign-in.

From ``backend/``, with application default credentials for the target project:

  python scripts/clear_x_oauth_tokens.py            # count only
  python scripts/clear_x_oauth_tokens.py --apply    # delete the token fields

Run it once no serving revision still offers the sign-in; running it again is harmless.
The account name, imported posts and memories stay.
"""

import argparse
from pathlib import Path
import sys
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from google.api_core.exceptions import NotFound
from google.cloud.firestore import DELETE_FIELD

from database._client import get_firestore_client

TOKEN_FIELDS = ('access_token', 'refresh_token', 'expires_at', 'scope')


def clear_tokens(db: Any, *, apply: bool) -> int:
    """Return how many X connections hold token fields; delete those fields when applying."""
    found = 0
    # Read every connection rather than x_connector_users: registration there was best effort.
    for snapshot in db.collection_group('integrations').select(list(TOKEN_FIELDS)).stream():
        fields = [field for field in TOKEN_FIELDS if field in (snapshot.to_dict() or {})]
        if snapshot.id != 'x' or not fields:
            continue
        found += 1
        if apply:
            try:
                snapshot.reference.update({field: DELETE_FIELD for field in fields})
            except NotFound:
                pass  # The account was deleted meanwhile.
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--apply', action='store_true', help='Delete the fields. Default only counts.')
    apply = parser.parse_args().apply
    found = clear_tokens(get_firestore_client(), apply=apply)
    print(f'X connections holding tokens: {found} ({"cleared" if apply else "dry run, nothing changed"})')


if __name__ == '__main__':
    main()
