"""Module-reload-safe Prometheus collector registration (moved from utils.episodes.metrics, SCA-5535).

Standalone on purpose: no package ``__init__`` runs on import, so importing it cannot
form a cycle with ``utils.metrics``. Importing it disables ``_created`` samples, as
importing ``utils.episodes.metrics`` did for every collector registered through it.
"""

from __future__ import annotations

from collections.abc import Mapping

from prometheus_client import REGISTRY, disable_created_metrics

disable_created_metrics()


def reuse_or_create(factory, name: str, documentation: str, labelnames: list[str], **kwargs):
    """Module-reload-safe collector: reuse only an identical registration, else raise."""
    registered = getattr(REGISTRY, '_names_to_collectors', {})
    existing = registered.get(name) if isinstance(registered, Mapping) else None
    if existing is not None:
        if type(existing) is not factory or list(getattr(existing, '_labelnames', ())) != list(labelnames):
            raise ValueError(f'metric {name} already registered with a different shape')
        return existing
    return factory(name, documentation, labelnames, **kwargs)
