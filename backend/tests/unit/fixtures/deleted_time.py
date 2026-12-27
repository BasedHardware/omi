"""Accounts with a deleted time, as every process holds them in memory, and what was listed for a person."""

from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

from google.api_core.exceptions import AlreadyExists

from config.deleted_time import Account, Span
from database import deleted_time as stored


def before(end: float, *passes: tuple[float | None, float]) -> Account:
    """Everything before ``end`` was deleted, and the time was set long before anything here came in."""
    return Account((Span(None, end),), tuple(Span(*one) for one in passes), since=-1e9)


class HeldRows:
    """Just enough of the client for ``users/{uid}/deletion_held``."""

    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], dict[str, Any]] = {}

    def collection(self, users: str) -> Any:
        assert users == 'users'
        return SimpleNamespace(document=lambda uid: SimpleNamespace(collection=lambda name: self._held(uid, name)))

    def _held(self, uid: str, name: str) -> Any:
        assert name == stored.HELD
        return SimpleNamespace(
            document=lambda key: SimpleNamespace(
                key=(uid, key), id=key, create=Mock(side_effect=self._create((uid, key)))
            )
        )

    def _create(self, key: tuple[str, str]) -> Any:
        def create(row: dict[str, Any], **_how: Any) -> None:
            if key in self.rows:
                raise AlreadyExists('there')
            self.rows[key] = row

        return create

    def batch(self) -> Any:
        waiting = []

        def commit(**_how: Any) -> None:
            for reference, row in waiting:
                self.rows.setdefault(reference.key, {}).update(row)

        return SimpleNamespace(set=lambda reference, row, merge: waiting.append((reference, row)), commit=commit)

    def get_all(self, references: Any, *, field_paths: list[str], **_how: Any) -> Any:
        assert field_paths == ['reason']
        for one in {reference.key for reference in references}:
            row = self.rows.get(one)
            yield SimpleNamespace(id=one[1], to_dict=lambda row=row: row and {'reason': row['reason']})

    def of(self, uid: str) -> list[dict[str, Any]]:
        return [row for (owner, _), row in self.rows.items() if owner == uid]


def switch_on(monkeypatch: Any, accounts: dict[str, Account | None], *, mode: str = 'on') -> HeldRows:
    """The switch, the list in memory and no way to read one account by itself."""
    held, alone = HeldRows(), Mock(side_effect=AssertionError('one account was looked up'))
    borders = stored.Borders(lambda: accounts, alone)
    borders.refresh()
    monkeypatch.setenv('DELETED_TIME_ENABLED', mode)
    monkeypatch.setattr(stored, 'borders', borders)
    monkeypatch.setattr(stored, 'get_data_plane_firestore_client', lambda: held)
    return held


def switch_on_unreadable(monkeypatch: Any) -> None:
    monkeypatch.setenv('DELETED_TIME_ENABLED', 'on')
    down = Mock(side_effect=stored.DeletedTimeUnreadable('down'))
    monkeypatch.setattr(stored, 'borders', SimpleNamespace(known=down, of=down))


def nothing_can_be_listed(monkeypatch: Any) -> None:
    """The borders are known, but no row for a person can be written."""
    monkeypatch.setattr(stored, 'get_data_plane_firestore_client', Mock(side_effect=TimeoutError()))
