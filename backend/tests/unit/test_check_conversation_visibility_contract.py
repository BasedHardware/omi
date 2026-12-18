"""Fixtures for scripts/check_conversation_visibility_contract.py (#28822, #29027, #28716)."""

import sys
import textwrap
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from scripts import check_conversation_visibility_contract as check  # noqa: E402


def _src(body: str) -> str:
    return textwrap.dedent(body)


# Shapes of the pre-fix trees: 99d3c5a34a6 (#28822), 47bf99e13d2 (#29027), 72336307c97 (#28716).
PRE_28822_CONVERSATIONS = _src("""
    def is_visible_conversation(conversation, *, hide_home=False):
        if not conversation:
            return False
        return not (hide_home and conversation.get('home_hidden'))

    class _Scout:
        def __init__(self, *, sort_field):
            self.fields = sorted({sort_field, 'recording', 'home_hidden', 'deleted'})

        def hidden(self, row):
            return bool(row.get('home_hidden') or row.get('deleted'))
    """)
POST_28822_CONVERSATIONS = _src("""
    from models.pre_pairing_quarantine import is_pre_pairing_quarantined

    def is_visible_conversation(conversation, *, hide_home=False):
        if not conversation or is_pre_pairing_quarantined(conversation):
            return False
        return not (hide_home and conversation.get('home_hidden'))

    class _Scout:
        def __init__(self, *, sort_field):
            self.fields = sorted({sort_field, 'recording', 'home_hidden', 'pre_pairing_quarantined', 'deleted'})

        def hidden(self, row):
            return bool(is_pre_pairing_quarantined(row) or row.get('home_hidden') or row.get('deleted'))
    """)
PRE_28822_HOME_INDEX = _src("""
    FLAGS = ('recording', 'home_hidden')

    def visible(row):
        return not any(row.get(flag) for flag in FLAGS)
    """)
POST_28822_HOME_INDEX = _src("""
    from models.pre_pairing_quarantine import is_pre_pairing_quarantined
    FLAGS = ('recording', 'home_hidden')

    def visible(row):
        return not is_pre_pairing_quarantined(row) and not any(row.get(flag) for flag in FLAGS)
    """)
PRE_29027_SHARED_CHAT = _src("""
    def resolve_shared_public_conversation(conversation_id, *, owner_lookup=None):
        uid = owner_lookup(conversation_id)
        return uid
    """)
POST_29027_SHARED_CHAT = _src("""
    from database import conversation_tombstones

    def resolve_shared_public_conversation(conversation_id, *, owner_lookup=None, tombstone_lookup=None):
        lookup_tombstone = tombstone_lookup or conversation_tombstones.is_deleted
        uid = owner_lookup(conversation_id)
        if lookup_tombstone(uid, conversation_id):
            raise LookupError()
        return uid
    """)
PRE_28716_HELD = _src("""
    def fetch_held_unit_audio(uid, segment_id):
        return artifacts.fetch_audio(segment_id)
    """)
POST_28716_HELD = _src("""
    def fetch_held_unit_audio(uid, segment_id):
        try:
            return artifacts.fetch_audio(segment_id)
        except BatchPrivacyBlocked as error:
            if error.reason is BatchPrivacyReason.CONVERSATION_DELETED:
                raise HeldUnitNotFound() from error
            raise
    """)


class ConversationVisibilityContractTest(unittest.TestCase):
    def test_pre_28822_conversations_fails_predicates_and_projection(self):
        path = 'backend/database/conversations.py'
        gates = check.gate_findings(path, PRE_28822_CONVERSATIONS)
        self.assertEqual(2, len(gates), gates)
        self.assertIn('is_visible_conversation no longer references is_pre_pairing_quarantined', gates[0])
        self.assertIn('_Scout.hidden no longer references is_pre_pairing_quarantined', gates[1])
        projections = check.projection_findings(path, PRE_28822_CONVERSATIONS)
        self.assertEqual(1, len(projections), projections)
        self.assertIn(":9: field projection reads 'home_hidden' without 'pre_pairing_quarantined'", projections[0])

    def test_post_28822_conversations_passes(self):
        path = 'backend/database/conversations.py'
        self.assertEqual([], check.gate_findings(path, POST_28822_CONVERSATIONS))
        self.assertEqual([], check.projection_findings(path, POST_28822_CONVERSATIONS))

    def test_home_visibility_index_gate(self):
        path = 'backend/database/home_visibility_index.py'
        problems = check.gate_findings(path, PRE_28822_HOME_INDEX)
        self.assertEqual(1, len(problems), problems)
        self.assertIn('visible no longer references is_pre_pairing_quarantined (#28822 regression)', problems[0])
        self.assertEqual([], check.gate_findings(path, POST_28822_HOME_INDEX))

    def test_shared_chat_tombstone_gate(self):
        path = 'backend/utils/conversations/shared_chat.py'
        problems = check.gate_findings(path, PRE_29027_SHARED_CHAT)
        self.assertEqual(1, len(problems), problems)
        self.assertIn('resolve_shared_public_conversation no longer references is_deleted (#29027', problems[0])
        self.assertEqual([], check.gate_findings(path, POST_29027_SHARED_CHAT))

    def test_held_audio_deleted_reason_gate(self):
        path = 'backend/utils/sync/held_local_replay.py'
        problems = check.gate_findings(path, PRE_28716_HELD)
        self.assertEqual(1, len(problems), problems)
        self.assertIn('fetch_held_unit_audio no longer references CONVERSATION_DELETED (#28716', problems[0])
        self.assertEqual([], check.gate_findings(path, POST_28716_HELD))

    def test_renamed_gate_fails(self):
        problems = check.gate_findings('backend/utils/sync/held_local_replay.py', 'def fetch_held_audio():\n    pass\n')
        self.assertEqual(1, len(problems), problems)
        self.assertIn('visibility gate fetch_held_unit_audio is missing', problems[0])

    def test_repository_is_clean(self):
        self.assertEqual([], check.run(BACKEND_DIR.parent))


if __name__ == '__main__':
    unittest.main()
