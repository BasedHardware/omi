from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from routers import memories


def test_delete_memory_hides_storage_error_details(monkeypatch):
    service = Mock()
    service.delete.side_effect = ValueError("private storage details")
    monkeypatch.setattr(memories, "MemoryService", lambda **kwargs: service)

    with pytest.raises(HTTPException) as error:
        memories.delete_memory("missing", uid="owner")

    service.delete.assert_called_once_with("owner", "missing")
    assert error.value.status_code == 404
    assert error.value.detail == "Memory not found"
