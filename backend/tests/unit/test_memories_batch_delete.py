"""Universal DELETE /v3/memories/batch contract tests."""

from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from database.legal_holds import DestructiveGateTakeover, DestructiveOperationInProgress, LegalHoldAuthorityUnavailable
from routers import memories as mem_mod
from tests.unit._account_gate import answered
from utils.other.account_gate_app import register_account_gate_handlers


def _service(monkeypatch, *, error=None):
    service = MagicMock()
    if error is not None:
        service.delete_batch.side_effect = error
    monkeypatch.setattr(mem_mod, "MemoryService", lambda **_kwargs: service)
    return service


def test_batch_delete_deduplicates_ids_and_calls_universal_service_once(monkeypatch):
    service = _service(monkeypatch)
    result = mem_mod.delete_memories_batch(
        data=mem_mod.BatchDeleteMemoriesRequest(memory_ids=["a", "a", "b", "a"]), uid="uid-former-cohort"
    )
    assert result == {"status": "ok"}
    service.delete_batch.assert_called_once_with("uid-former-cohort", ["a", "b"])
    service.delete.assert_not_called()


def test_batch_delete_is_empty_noop_without_service_mutation(monkeypatch):
    service = _service(monkeypatch)
    result = mem_mod.delete_memories_batch(data=mem_mod.BatchDeleteMemoriesRequest(memory_ids=[]), uid="uid-any")
    assert result == {"status": "ok"}
    service.delete_batch.assert_not_called()


@pytest.mark.parametrize("status_code", [402, 404, 413])
def test_batch_delete_preserves_service_error_mapping(monkeypatch, status_code):
    service = _service(monkeypatch, error=HTTPException(status_code=status_code, detail=f"status-{status_code}"))
    with pytest.raises(HTTPException) as error:
        mem_mod.delete_memories_batch(
            data=mem_mod.BatchDeleteMemoriesRequest(memory_ids=["valid", "locked-or-missing"]), uid="uid-arbitrary"
        )
    assert error.value.status_code == status_code
    assert error.value.detail == f"status-{status_code}"
    service.delete_batch.assert_called_once_with("uid-arbitrary", ["valid", "locked-or-missing"])


def test_batch_delete_maps_unexpected_value_error_to_not_found(monkeypatch):
    service = _service(monkeypatch, error=ValueError("memory not found"))
    with pytest.raises(HTTPException) as error:
        mem_mod.delete_memories_batch(
            data=mem_mod.BatchDeleteMemoriesRequest(memory_ids=["missing"]), uid="uid-arbitrary"
        )
    assert error.value.status_code == 404


def test_batch_delete_route_has_no_legacy_or_mirror_mutation():
    source = mem_mod.__file__ and open(mem_mod.__file__, encoding="utf-8").read()
    start = source.index("def delete_memories_batch")
    route = source[start : source.index("def delete_memory(", start + 1)]
    assert "service.delete_batch(uid, memory_ids)" in route
    assert "service.delete(uid, memory_id)" not in route
    assert "memories_db" not in route
    assert "delete_memory_vectors" not in route
    assert "_mirror_delete" not in source


def test_batch_delete_request_model_preserves_released_limit_and_empty_contract():
    assert mem_mod.MEMORIES_BATCH_DELETE_MAX == 100
    assert len(mem_mod.BatchDeleteMemoriesRequest(memory_ids=[f"m{i}" for i in range(100)]).memory_ids) == 100
    assert mem_mod.BatchDeleteMemoriesRequest(memory_ids=[]).memory_ids == []
    with pytest.raises(ValidationError):
        mem_mod.BatchDeleteMemoriesRequest(memory_ids=[f"m{i}" for i in range(101)])


def test_batch_delete_rate_limit_and_route_order_are_preserved():
    from utils.rate_limit_config import RATE_POLICIES

    assert RATE_POLICIES["memories:delete_batch"] == (10, 3600)
    delete_paths = [route.path for route in mem_mod.router.routes if "DELETE" in getattr(route, "methods", set())]
    assert delete_paths.index("/v3/memories/batch") < delete_paths.index("/v3/memories/{memory_id}")


def test_delete_memory_maps_gate_busy_to_409_not_500(monkeypatch):
    service = MagicMock()
    service.delete.side_effect = DestructiveOperationInProgress("another destructive operation owns the account gate")
    monkeypatch.setattr(mem_mod, "MemoryService", lambda **_kwargs: service)
    error = answered("DELETE", "/v3/memories/{memory_id}", lambda: mem_mod.delete_memory("mem-1", uid="uid-gate"))
    assert error.status_code == 409
    assert error.detail == "account_gate_busy"
    assert error.headers["Retry-After"] == "2"


def test_batch_delete_maps_gate_busy_to_409_not_500(monkeypatch):
    service = _service(
        monkeypatch,
        error=DestructiveOperationInProgress("another destructive operation owns the account gate"),
    )
    data = mem_mod.BatchDeleteMemoriesRequest(memory_ids=["a", "b"])
    error = answered("DELETE", "/v3/memories/batch", lambda: mem_mod.delete_memories_batch(data=data, uid="uid-gate"))
    assert error.status_code == 409
    assert error.detail == "account_gate_busy"
    assert error.headers["Retry-After"] == "2"
    service.delete_batch.assert_called_once_with("uid-gate", ["a", "b"])


@pytest.mark.parametrize(
    "error_type", [DestructiveGateTakeover, DestructiveOperationInProgress, LegalHoldAuthorityUnavailable]
)
@pytest.mark.parametrize("path", ["single", "batch", "all", "default"])
def test_memory_delete_routes_map_transaction_fence_with_retry_after(monkeypatch, error_type, path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    fence = error_type("canonical mutation blocked by destructive operation")
    service = MagicMock()
    method = {"single": "delete", "batch": "delete_batch", "all": "delete_all", "default": "delete_default"}[path]
    getattr(service, method).side_effect = fence
    monkeypatch.setattr(mem_mod, "MemoryService", lambda **_kwargs: service)
    app = FastAPI()
    register_account_gate_handlers(app)
    app.include_router(mem_mod.router)
    app.dependency_overrides[mem_mod.auth.get_current_user_uid] = lambda: "uid-gate"
    # The route dependencies wrap auth with the released rate-limit policy.
    for route in mem_mod.router.routes:
        if "DELETE" in getattr(route, "methods", set()):
            for dependency in route.dependant.dependencies:
                if dependency.name == "uid":
                    app.dependency_overrides[dependency.call] = lambda: "uid-gate"
    client = TestClient(app)
    if path == "batch":
        response = client.request("DELETE", "/v3/memories/batch", json={"memory_ids": ["mem-1"]})
    elif path == "single":
        response = client.delete("/v3/memories/mem-1")
    else:
        response = client.delete(f"/v3/memories?scope={path}")
    assert response.status_code == 409
    assert response.json() == {"detail": "account_gate_busy"}
    assert response.headers["Retry-After"] == "2"


def test_trial_observes_only_successful_id_mutations(monkeypatch):
    service = _service(monkeypatch)
    changed = MagicMock()
    monkeypatch.setattr(mem_mod.l1_trial, 'record_changes', changed)
    service.delete.side_effect = ValueError('not found')
    with pytest.raises(HTTPException):
        mem_mod.delete_memory('missing', uid='u')
    changed.assert_not_called()
    service.delete.side_effect = None
    mem_mod.edit_memory('a', request=mem_mod.MemoryValueRequest(value='updated'), uid='u')
    mem_mod.delete_memory('b', uid='u')
    mem_mod.delete_memories_batch(mem_mod.BatchDeleteMemoriesRequest(memory_ids=['a', 'c', 'c']), uid='u')
    assert [call.args for call in changed.call_args_list] == [('u', ['a']), ('u', ['b']), ('u', ['a', 'c'])]
