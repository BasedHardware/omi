"""Occasion-window constants and the lifecycle v2 rollout bindings.

Occasion conversations (the episodes-beta live-session mode) were deleted with Episodes (SCA-5535).
``OCCASION_MAX_SPAN_SECONDS`` still caps a reconnected batch session's span.
"""

from __future__ import annotations

from config import recorded_time_tolerances as tolerances

OCCASION_MAX_SPAN_SECONDS = tolerances.MAX_EPISODE_SECONDS

# Explicit rollout bindings for inventory and operators. The generic parser in
# refactor_modes owns every read, including the two suffixes derived from a mode.
LIFECYCLE_V2_MODE_ENV = 'LIFECYCLE_V2_MODE'
LIFECYCLE_V2_PERCENT_ENV = 'LIFECYCLE_V2_MODE_SERVE_PERCENT'
LIFECYCLE_V2_DIGESTS_ENV = 'LIFECYCLE_V2_MODE_SERVE_UID_SHA256S'
