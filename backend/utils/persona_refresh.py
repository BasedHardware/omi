"""Daily persona refresh policy. Only a fully saved batch consumes the daily allowance."""

from collections.abc import Awaitable, Iterable
from typing import Any, Dict

from models.persona_sources import omi_writes_prompt
from utils.async_tasks import gather_safe


def prompt_is_refreshed(persona: Dict[str, Any]) -> bool:
    """Only the description waits when the owner typed the prompt or it came from posts."""
    return omi_writes_prompt(persona) or 'description' not in (persona.get('persona_rebuild') or [])


async def refresh_all(updates: Iterable[Awaitable[bool]]) -> bool:
    """Wait for every update so the gate cannot reopen while siblings are still writing."""
    results = await gather_safe(*updates, label='persona_refresh', max_concurrency=4)
    return all(result.ok and result.value for result in results)
