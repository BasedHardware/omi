"""The pool that deletes one account wipe's stored files, while its Omi flag is on."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future
from functools import partial
from typing import Any

from database.account_deletion_operational_holds import PurgeSubmit
from utils import omi_flags
from utils.executors import account_purge_executor, submit_with_context

ACCOUNT_PURGE_FLAG_KEY = 'account_purge_parallel'


def account_purge_pool(uid: str | None) -> Callable[[], PurgeSubmit | None] | None:
    """How to run the next page. Asked before every page, so turning the flag off slows a running purge down."""
    return partial(_submit, uid) if uid else None


def _submit(uid: str) -> PurgeSubmit | None:
    flag = omi_flags.resolve(ACCOUNT_PURGE_FLAG_KEY, uid)
    return _run_in_pool if flag is not None and flag.enabled else None


def _run_in_pool(erase: Callable[..., int], *args: Any) -> Future[int]:
    return submit_with_context(account_purge_executor, erase, *args)
