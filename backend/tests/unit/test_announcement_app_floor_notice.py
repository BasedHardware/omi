"""An app build below a firmware's app floor can be told to update the app.

CV1 firmware from 3.0.27 is offered only to app builds that can pair
(test_firmware_secure_link_gate.py), so an older build never installs it. An
older build can still meet a pendant another phone updated; the one channel
that reaches a build already in the store is an announcement targeted at app
versions below the floor. This pins the targeting that notice relies on.
"""

import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock

BACKEND_DIR = Path(__file__).resolve().parent.parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

os.environ.setdefault(
    "ENCRYPTION_SECRET",
    "omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv",
)

from tests.unit.memory_import_isolation import install_database_client_stub

install_database_client_stub()

import database.announcements as announcements_db

LAST_BUILD_BELOW_THE_FLOOR = '1.0.609'
NOTICE = {
    'id': 'update-the-app',
    'type': 'announcement',
    'created_at': datetime(2026, 12, 1, tzinfo=timezone.utc),
    'active': True,
    'targeting': {'app_version_max': LAST_BUILD_BELOW_THE_FLOOR, 'trigger': 'immediate'},
    'display': {'show_once': False, 'dismissible': True, 'priority': 100},
    'content': {
        'title': 'Update the Omi app',
        'body': 'Your Omi needs a newer app.',
        'cta': {'text': 'Update', 'action': 'url:https://omi.me/app'},
    },
}


def _firestore(dismissed=()):
    """Active announcements, and the caller's dismissed ids, as the query streams them."""
    client = MagicMock()
    notice = MagicMock(id=NOTICE['id'], exists=True)
    notice.to_dict.return_value = dict(NOTICE)
    client.collection.return_value.where.return_value.stream.return_value = [notice]
    dismissals = client.collection.return_value.document.return_value.collection.return_value
    dismissals.stream.return_value = [MagicMock(id=i) for i in dismissed]
    return client


def _pending(app_version, trigger='app_launch', dismissed=(), **kwargs):
    found = announcements_db.get_pending_announcements(
        'uid-1', app_version, 'ios', trigger, firestore_client=_firestore(dismissed), **kwargs
    )
    return [a.id for a in found]


def test_a_build_below_the_floor_is_told_to_update_at_launch_without_a_connected_pendant():
    # No firmware version: the old build may never finish connecting to the pendant.
    assert _pending('1.0.540+710') == ['update-the-app']
    assert _pending(f'{LAST_BUILD_BELOW_THE_FLOOR}+1749') == ['update-the-app']


def test_a_build_at_or_above_the_floor_never_sees_the_notice():
    assert _pending('1.0.610+1750') == []
    assert _pending('1.1.0+1800', firmware_version='3.0.27', device_model='Omi CV 1') == []


def test_the_notice_also_answers_the_upgrade_triggers_and_returns_after_a_dismissal():
    for trigger in ('version_upgrade', 'firmware_upgrade'):
        assert _pending('1.0.540+710', trigger=trigger, firmware_version='3.0.27') == ['update-the-app']
    assert _pending('1.0.540+710', dismissed=('update-the-app',)) == ['update-the-app']
