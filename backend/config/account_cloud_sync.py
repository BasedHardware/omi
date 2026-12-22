"""Account-level cloud sync policy shared by storage and HTTP callers."""

from collections.abc import Mapping


def account_cloud_sync_setting(data: Mapping[str, object]) -> object:
    """Default only an absent account field. Recording and job flags must be explicit."""
    return data.get('private_cloud_sync_enabled', True)
