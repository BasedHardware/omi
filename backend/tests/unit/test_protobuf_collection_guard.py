"""Protobuf collection guard fails chunk collection by name instead of letting upb abort."""

from types import ModuleType

import pytest

from testing.protobuf_collection_guard import (
    ProtobufCollectionGuard,
    ProtobufModuleEvictionError,
)


def test_guard_allows_unchanged_protobuf_modules():
    fake_modules = {
        "google.cloud.firestore_v1": ModuleType("google.cloud.firestore_v1"),
        "google._upb._message": ModuleType("google._upb._message"),
    }
    guard = ProtobufCollectionGuard(modules=fake_modules)
    guard.snapshot(origin="<sessionstart>")
    guard.before_collect("tests/unit/test_first.py")
    guard.after_collect("tests/unit/test_first.py")
    guard.before_collect("tests/unit/test_second.py")
    guard.after_collect("tests/unit/test_second.py")


def test_guard_names_offender_when_firestore_v1_is_replaced():
    original = ModuleType("google.cloud.firestore_v1")
    fake_modules = {"google.cloud.firestore_v1": original}
    guard = ProtobufCollectionGuard(modules=fake_modules)
    guard.snapshot(origin="<sessionstart>")

    guard.before_collect("tests/unit/test_offender.py")
    fake_modules["google.cloud.firestore_v1"] = ModuleType("google.cloud.firestore_v1")

    with pytest.raises(ProtobufModuleEvictionError) as exc_info:
        guard.before_collect("tests/unit/test_innocent_next.py")

    msg = str(exc_info.value)
    assert "tests/unit/test_offender.py" in msg
    assert "google.cloud.firestore_v1" in msg
    assert "replaced" in msg
    # Guard must not silently restore the module.
    assert fake_modules["google.cloud.firestore_v1"] is not original


def test_guard_pins_late_loaded_upb_and_catches_subsequent_eviction():
    fake_modules: dict[str, ModuleType] = {}
    guard = ProtobufCollectionGuard(modules=fake_modules)
    guard.snapshot(origin="<sessionstart>")

    # First test legitimately loads google._upb._message during collection.
    guard.before_collect("tests/unit/test_loader.py")
    upb_mod = ModuleType("google._upb._message")
    fake_modules["google._upb._message"] = upb_mod
    guard.after_collect("tests/unit/test_loader.py")

    # Second test evicts it.
    guard.before_collect("tests/unit/test_evictor.py")
    fake_modules.pop("google._upb._message")

    with pytest.raises(ProtobufModuleEvictionError) as exc_info:
        guard.after_collect("tests/unit/test_evictor.py")

    msg = str(exc_info.value)
    assert "tests/unit/test_evictor.py" in msg
    assert "google._upb._message" in msg
    assert "evicted" in msg
    assert "google._upb._message" not in fake_modules
