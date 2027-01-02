"""Which deployment this process is, for checks that must hold only in production."""

from __future__ import annotations

from collections.abc import Mapping
import os

from utils.staging_fence import is_staging


def is_production_deployment(env: Mapping[str, str] | None = None) -> bool:
    """Staging also runs ``OMI_ENV_STAGE=prod``; its own identity is ``OMI_DEPLOYMENT``."""
    env = os.environ if env is None else env
    return (env.get('OMI_ENV_STAGE') or '').strip().lower() == 'prod' and not is_staging(env)
