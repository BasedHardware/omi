"""Stub modules for fresh-import tests of ``services.users.account_deletion``.

The account-deletion service binds its collaborators at import time, so the
sanctioned Tier-2 "fake must precede import" fixtures (``testing.import_isolation``)
must stub each module the service imports. These two stubs carry real values on
purpose:

- the policy constants are branched on by the service, so a MagicMock would make
  every comparison take the mock path;
- ``OperationalStorageHoldBlocked`` must be a real exception type, because
  ``isinstance`` against a mock raises ``TypeError``.
"""

from unittest.mock import MagicMock

from testing.import_isolation import AutoMockModule


def account_deletion_policy_stub() -> AutoMockModule:
    module = AutoMockModule("database.account_deletion_policy")
    module.ACCOUNT_DELETION_HOLD_BLOCKED_STATUS = "blocked_operational_hold"
    module.ACCOUNT_DELETION_HOLD_BLOCK_OPERATION = "owner_storage_objects"
    module.ACCOUNT_DELETION_HOLD_BLOCK_CLASS = "OperationalStorageHoldBlocked"
    module.PARK_OPERATIONAL_STORAGE_HOLD_WIPES = True
    return module


def account_deletion_holds_stub() -> AutoMockModule:
    class _OperationalStorageHoldBlocked(RuntimeError):
        pass

    module = AutoMockModule("database.account_deletion_operational_holds")
    module.OperationalStorageHoldBlocked = _OperationalStorageHoldBlocked
    return module


def account_deletion_plugin_holdback_stub() -> AutoMockModule:
    class _PluginHoldbackReadError(RuntimeError):
        def __init__(self, message: str = '', *, reason: str = 'holdback_unavailable') -> None:
            super().__init__(message)
            self.reason = reason

    class _PluginHoldbackMarkerMissingError(_PluginHoldbackReadError):
        def __init__(self, message: str = 'account deletion marker is missing') -> None:
            super().__init__(message, reason='marker_missing')

    module = AutoMockModule("database.account_deletion_plugin_holdback")
    module.PluginHoldbackReadError = _PluginHoldbackReadError
    module.PluginHoldbackMarkerMissingError = _PluginHoldbackMarkerMissingError
    module.read_preserved_plugin_app_ids = MagicMock(return_value=frozenset())
    module.resolve_preserved_plugin_app_ids_for_account = MagicMock(return_value=frozenset())
    module.log_plugin_holdback_unavailable = MagicMock()
    module.verify_global_plugin_holdback_store = MagicMock()
    return module
