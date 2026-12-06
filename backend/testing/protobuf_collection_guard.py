"""Fail chunk collection by name if a test file evicts or replaces upb protobuf modules.

The protobuf upb C extension aborts the interpreter (SIGSEGV / fatal descriptor
collision) when ``google.cloud.firestore_v1`` or ``google._upb._message`` is
evicted from ``sys.modules`` and re-executed by a later test module in the same
process. This pytest plugin pins the identity of those modules as soon as they
are observed and checks before each subsequent test module is collected: if an
earlier file replaced or evicted either module, collection stops immediately
with a clear error naming that file instead of letting the next import crash
the worker.

Do not silently restore the module and continue: a silent restore would hide
the offending file and corrupt the test that installed the stub.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Mapping

GUARDED_PROTOBUF_MODULES: tuple[str, ...] = (
    "google.cloud.firestore_v1",
    "google._upb._message",
)


class ProtobufModuleEvictionError(RuntimeError):
    """Raised before collecting the next test module when a prior file broke a pinned protobuf module."""


class ProtobufCollectionGuard:
    """Tracks ``id()`` of guarded protobuf modules across test-module collections."""

    def __init__(self, modules: Mapping[str, Any] | None = None) -> None:
        self._modules: Mapping[str, Any] = sys.modules if modules is None else modules
        self._pinned: dict[str, tuple[int, str]] = {}
        self._last_collected: str | None = None

    def reset(self) -> None:
        self._pinned.clear()
        self._last_collected = None

    def snapshot(self, origin: str = "<sessionstart>") -> None:
        for name in GUARDED_PROTOBUF_MODULES:
            if name in self._pinned:
                continue
            mod = self._modules.get(name)
            if mod is not None:
                self._pinned[name] = (id(mod), origin)

    def check(self, *, next_path: str | None = None) -> None:
        for name, (expected_id, loaded_by) in self._pinned.items():
            current = self._modules.get(name)
            if current is None or id(current) != expected_id:
                action = "evicted" if current is None else "replaced"
                offender = self._last_collected or "<unknown test file>"
                next_note = f" before collecting {next_path}" if next_path else ""
                raise ProtobufModuleEvictionError(
                    f"Protobuf collection guard: {offender} {action} {name!r} "
                    f"(originally loaded at {loaded_by}){next_note}. "
                    f"Isolate {offender} instead of batching it in a shared pytest process."
                )

    def before_collect(self, module_path: Path | str) -> None:
        path_str = str(module_path)
        self.check(next_path=path_str)
        self.snapshot(origin=self._last_collected or "<sessionstart>")
        self._last_collected = path_str

    def after_collect(self, module_path: Path | str) -> None:
        path_str = str(module_path)
        self._last_collected = path_str
        self.check()
        self.snapshot(origin=path_str)


_guard = ProtobufCollectionGuard()


def snapshot_guarded_protobuf_modules(origin: str = "<conftest>") -> None:
    _guard.snapshot(origin=origin)


def pytest_sessionstart(session: Any) -> None:  # noqa: ARG001
    _guard.reset()
    _guard.snapshot(origin="<sessionstart>")


def pytest_pycollect_makemodule(module_path: Any, parent: Any) -> None:  # noqa: ARG001
    _guard.before_collect(module_path)
    return None


def pytest_collectreport(report: Any) -> None:
    nodeid = getattr(report, "nodeid", "")
    if nodeid and nodeid.endswith(".py"):
        _guard.after_collect(nodeid)
