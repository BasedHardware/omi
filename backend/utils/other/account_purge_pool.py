"""The pool that deletes one account wipe's stored files, while its Omi flag is on."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future
import contextvars
from functools import partial
from typing import Any

from database.account_deletion_operational_holds import PurgeSubmit
from utils import omi_flags
from utils.executors import account_purge_executor

ACCOUNT_PURGE_FLAG_KEY = 'account_purge_parallel'
ACCOUNT_PURGE_MAX_SNAPSHOT_AGE_SECONDS = 300.0


def account_purge_pool(uid: str | None) -> Callable[[], PurgeSubmit | None] | None:
    """How to run the next page. Asked before every page, so turning the flag off slows a running purge down."""
    return partial(_submit, uid) if uid else None


def _submit(uid: str) -> PurgeSubmit | None:
    flag = omi_flags.resolve(ACCOUNT_PURGE_FLAG_KEY, uid)
    # A store that stopped answering keeps its last rule, which would hide an "off". Its age is then infinite.
    fresh = omi_flags.snapshot_age_seconds() <= ACCOUNT_PURGE_MAX_SNAPSHOT_AGE_SECONDS
    return _run_in_pool if fresh and flag is not None and flag.enabled else None


def _run_in_pool(erase: Callable[..., int], *args: Any) -> Future[int]:
    # Not submit_with_context: it logs what a call raised, and a storage error names the owner's file.
    # The purge reads every result itself.
    return account_purge_executor.submit(contextvars.copy_context().run, erase, *args)
