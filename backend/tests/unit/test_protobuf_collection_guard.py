"""Protobuf collection guard fails chunk collection by name instead of letting upb abort."""

import sys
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
    guard.snapshot(origin="<conftest>")
    guard.before_collect("tests/unit/test_first.py")
    guard.before_collect("tests/unit/test_second.py")


def test_guard_allows_isolated_single_file_to_stub_protobuf():
    original = ModuleType("google._upb._message")
    fake_modules = {"google._upb._message": original}
    guard = ProtobufCollectionGuard(modules=fake_modules)
    guard.snapshot(origin="<conftest>")

    guard.before_collect("tests/unit/test_isolated_stubber.py")
    # Isolated file stubs google._upb._message for itself; no next file is collected.
    fake_modules["google._upb._message"] = ModuleType("google._upb._message")
    assert fake_modules["google._upb._message"] is not original


def test_guard_names_offender_when_firestore_v1_is_replaced():
    original = ModuleType("google.cloud.firestore_v1")
    fake_modules = {"google.cloud.firestore_v1": original}
    guard = ProtobufCollectionGuard(modules=fake_modules)
    guard.snapshot(origin="<conftest>")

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
    guard.snapshot(origin="<conftest>")

    # First test legitimately loads google._upb._message during collection.
    guard.before_collect("tests/unit/test_loader.py")
    upb_mod = ModuleType("google._upb._message")
    fake_modules["google._upb._message"] = upb_mod

    # Second test starts collecting (guard pins google._upb._message to test_loader.py), then evicts it.
    guard.before_collect("tests/unit/test_evictor.py")
    fake_modules.pop("google._upb._message")

    with pytest.raises(ProtobufModuleEvictionError) as exc_info:
        guard.before_collect("tests/unit/test_innocent_third.py")

    msg = str(exc_info.value)
    assert "tests/unit/test_evictor.py" in msg
    assert "tests/unit/test_loader.py" in msg
    assert "google._upb._message" in msg
    assert "evicted" in msg
    assert "google._upb._message" not in fake_modules


def test_guard_detects_eviction_of_the_backend_firestore_client_package():
    from database._client import firestore

    package = firestore.Client.__module__.rsplit(".", 1)[0]
    modules = {package: sys.modules[package]}
    guard = ProtobufCollectionGuard(modules=modules)
    guard.before_collect("test_stub.py")
    del modules[package]
    with pytest.raises(ProtobufModuleEvictionError, match="test_stub.py"):
        guard.before_collect("test_next.py")
