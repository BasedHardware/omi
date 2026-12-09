"""Failures shared by canonical memory apply and destructive job runners."""


class CanonicalApplyStateUnavailable(RuntimeError):
    """The canonical apply-control state cannot be safely read or provisioned."""


class CanonicalApplyAccountDeletionBlocked(CanonicalApplyStateUnavailable):
    """A durable account-deletion marker fences canonical apply."""
