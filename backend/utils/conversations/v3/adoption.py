"""Adoption of stored builder rows that a plan names but the pass did not load (#27655).

A builder pass plans a conversation id that is already stored outside its loaded closure: the stored row is adopted
as that window's prior and the pass replans, so the commit never writes over it. An adopted row joins the replan's
ownership index, so the replan can split the stretch at another stored row's start and plan that id for the first
time. Adoption therefore repeats for ids no earlier round read, at most ``ADOPT_ROUNDS`` times per plan and only
while a round adopts something. A row the store refuses (deleted, tombstoned, a recording, not a builder row) is read
once; it, and any id still unadopted after the last round, reaches the commit's existence guard and parks the owner.
"""

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from utils.conversations.v3 import metrics

logger = logging.getLogger(__name__)

ADOPT_ROUNDS = 3


async def adopt(
    rows: list[dict[str, Any]],
    existing: dict[str, dict[str, Any]],
    read: Callable[[list[str]], Awaitable[dict[str, dict[str, Any]]]],
    replan: Callable[[], Awaitable[list[dict[str, Any]]]],
) -> tuple[list[dict[str, Any]], int]:
    """The planned rows after adoption, and how many rounds adopted a row. ``existing`` gains every adopted row.

    ``read`` returns the adoptable stored rows among the ids it is given; ``replan`` plans again from ``existing``.
    """
    checked: set[str] = set()
    rounds = 0
    for _ in range(ADOPT_ROUNDS):
        unseen = [row['id'] for row in rows if row['id'] not in existing and row['id'] not in checked]
        if not unseen:
            break
        checked.update(unseen)
        adopted = await read(unseen)
        if not adopted:
            break
        rounds += 1
        metrics.ADOPTED.inc(len(adopted))
        logger.info('v3 reconcile adopted existing derived rows count=%d round=%d', len(adopted), rounds)
        existing.update(adopted)
        rows = await replan()
    return rows, rounds
