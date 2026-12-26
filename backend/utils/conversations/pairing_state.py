"""The pairing state the app asks for, and the lookup of the account's first Omi use that runs beside the answer."""

from __future__ import annotations

from typing import Any

from database import device_pairing_state, first_omi_use
from utils.executors import db_executor, run_blocking, submit_with_context


async def read_or_record_pairing(
    uid: str, device_key: str, *, firmware_version: str | None, mark_paired: bool
) -> dict[str, Any]:
    state = await run_blocking(
        db_executor,
        device_pairing_state.get_or_update_device_pairing_state,
        uid,
        device_key,
        firmware_version=firmware_version,
        mark_paired=mark_paired,
    )
    if state['first_device_paired_at']:
        submit_with_context(db_executor, first_omi_use.remember_first_omi_use, uid)  # The app does not wait for it.
    return state
