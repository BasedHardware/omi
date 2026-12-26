"""Demand scheduling is retired: these constants answer the callers that still import them."""


def enabled(uid: str | None = None) -> bool:
    return False


def surface_reporting_enabled() -> bool:
    return False
