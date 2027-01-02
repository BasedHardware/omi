"""Exercise the full checkout separately from the small unit fixtures."""

import json

from scripts import check_conversation_readers as guard


def test_repository_conversation_reader_inventory():
    with guard.REGISTRY.open() as registry:
        assert guard.check(json.load(registry)) == 0
