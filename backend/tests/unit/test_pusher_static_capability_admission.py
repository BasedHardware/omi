"""Pusher startup rejects a revision that cannot mutate canonical memory."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

import pusher.main as pusher_main
from config import batch_ready_count_cap, deletion_marker_found_cache
from database import pinecone_mutation_lifecycle, pinecone_partition_state


@pytest.mark.parametrize(
    'env',
    [
        {'MEMORY_ENABLED': 'on', 'SONIOX_API_KEY': 'test-key'},
        {'MEMORY_ENABLED': 'true', 'SONIOX_API_KEY': 'test-key'},
    ],
)
def test_pusher_static_capability_admission_accepts_runtime_writable_modes(env: dict[str, str]) -> None:
    pusher_main._validate_static_capabilities(env)


@pytest.mark.parametrize(
    'env',
    [
        {},
        {'MEMORY_ENABLED': 'off'},
        {'MEMORY_ENABLED': 'invalid'},
        {'MEMORY_MODE': 'write'},
    ],
)
def test_pusher_static_capability_admission_rejects_non_writable_modes(env: dict[str, str]) -> None:
    with pytest.raises(RuntimeError, match='conversation.finalize.persisted requires memory.canonical.mutate'):
        pusher_main._validate_static_capabilities(env)


async def test_pusher_startup_checks_static_capability_before_starting_background_work(monkeypatch) -> None:
    monkeypatch.setenv('MEMORY_ENABLED', 'off')
    monkeypatch.delenv('MEMORY_MODE', raising=False)
    start_background_task = MagicMock()
    monkeypatch.setattr(pusher_main, 'start_background_task', start_background_task)

    with pytest.raises(RuntimeError, match='static capability admission failed'):
        await pusher_main.startup_event()

    start_background_task.assert_not_called()


async def test_pusher_startup_keeps_unset_rollouts_inactive(monkeypatch) -> None:
    for config in (batch_ready_count_cap, deletion_marker_found_cache):
        monkeypatch.delenv(config.KILL_SWITCH_ENV, raising=False)
        monkeypatch.setattr(config, '_enabled_when_unset', True)

    assert batch_ready_count_cap.effective(10) == 10
    assert deletion_marker_found_cache.found_status_cache_enabled()

    monkeypatch.setattr(pusher_main, '_validate_static_capabilities', MagicMock())
    monkeypatch.setattr(pinecone_partition_state, 'start_mutations', MagicMock())
    monkeypatch.setattr(pinecone_mutation_lifecycle, 'install_shutdown_drain', MagicMock())
    monkeypatch.setattr(pusher_main.app.state, 'pinecone_restore_signal', None, raising=False)
    monkeypatch.setattr(pusher_main, 'install_month_shadow', MagicMock())
    monkeypatch.setattr(pusher_main, 'start_background_task', lambda coroutine, **_: coroutine.close())
    monkeypatch.setattr(pusher_main.server_text, 'warm', owner_list := AsyncMock())
    await pusher_main.startup_event()

    owner_list.assert_awaited_once_with()
    assert batch_ready_count_cap.effective(10) is None
    assert not deletion_marker_found_cache.found_status_cache_enabled()
    monkeypatch.setenv(batch_ready_count_cap.KILL_SWITCH_ENV, 'true')
    monkeypatch.setenv(deletion_marker_found_cache.KILL_SWITCH_ENV, 'false')
    assert batch_ready_count_cap.effective(10) == 10
    assert not deletion_marker_found_cache.found_status_cache_enabled()
    monkeypatch.setenv(deletion_marker_found_cache.KILL_SWITCH_ENV, 'true')
    assert deletion_marker_found_cache.found_status_cache_enabled()
