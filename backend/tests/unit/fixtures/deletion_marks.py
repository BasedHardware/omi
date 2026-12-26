"""The deletion-request marks a mass send reads, for the sender tests: the real ``utils.mass_sends`` runs over them."""

import pytest

from utils import mass_sends


class DeletionMarks:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.uids: set[str] = set()
        self.readable = True
        self.loads = 0
        monkeypatch.setattr(mass_sends.deletion_requests, 'marked_uids', self._load)

    def _load(self) -> frozenset[str]:
        self.loads += 1
        if not self.readable:
            raise RuntimeError('firestore down')
        return frozenset(self.uids)
