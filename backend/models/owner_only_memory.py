"""The list row that only the signed-in owner receives."""

from typing import Literal

from models.memories import MemoryDB


class OwnerOnlyMemoryDB(MemoryDB):
    """The client shows this row with a lock."""

    owner_only: Literal[True] = True
