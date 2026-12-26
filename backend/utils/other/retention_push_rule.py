"""The Omi rule behind a retention push: its switch and the payload it reads its values from.

The env var each push already had stays the hard switch: ``off`` there is off whatever the rule
says. The rule is the normal one: inactive is off, and variant ``dry_run`` is a dry run. A push
whose rule was never written, or whose flag store is not bound or could not be read (the store
counts that fallback itself), runs on its env switch and its built-in values, as it did before
the rule existed.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from typing import Any, Optional, Tuple

import utils.other.retention_push_config as config
from utils import omi_flags
from utils.observability.fallback import record_fallback

MODE_OFF, MODE_DRY_RUN, MODE_ON = 'off', 'dry_run', 'on'


def mode(key: str, env_mode: str) -> str:
    """The push's mode from its env switch and the Omi rule ``key``."""
    if env_mode == MODE_OFF:
        return MODE_OFF
    rule = omi_flags.snapshot().rules.get(key)
    if rule is None:
        return env_mode
    if not rule.active:
        return MODE_OFF
    return MODE_DRY_RUN if rule.variant == config.DRY_RUN_VARIANT else env_mode


@lru_cache(maxsize=32)
def _parsed(key: str, payload: Optional[str]) -> Tuple[Any, Optional[str]]:
    """(the plan, the field a refused payload failed on). One payload is parsed once a process."""
    read = config.READERS[key][0]
    try:
        return read(payload), None
    except config.PayloadError as problem:
        return read(None), str(problem).split(':')[0]


def plan(key: str, name: str, log: Optional[logging.Logger] = None) -> Any:
    """What the push behind rule ``key`` says and when: its payload, or the built-in values when
    it carries none or one that does not read. With ``log`` (once a pass) a refused payload is
    said at error level and counted as a fallback."""
    rule = omi_flags.snapshot().rules.get(key)
    found, refused_field = _parsed(key, rule.payload if rule is not None else None)
    if refused_field is not None and log is not None:
        log.error('%s payload_refused field=%s', name, refused_field)
        record_fallback(
            component='feature_flags',
            from_mode=f'{name}_payload',
            to_mode=f'{name}_built_in',
            reason='other',
            outcome='degraded',
            log=log,
        )
    return found


def config_line(key: str, found: Any) -> str:
    """``source=... fingerprint=...`` for a pass's log line: which values it ran on."""
    return f'source={found.source} fingerprint={config.fingerprint_of(key, found)}'
