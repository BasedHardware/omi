"""Operator-script precondition for the SCA-6157 legacy-month billing switch.

Owns one rule: an operator script that can reach a legacy-month reader runs only when its
own environment states ``BATCH_ALLOWANCE_LEGACY_PERIOD_ENABLED`` explicitly. The services
read the switch through ``config.policy.kill_switches`` under the runtime_env pin. An
operator shell has no manifest, so the code default (on) would bill legacy months while
the services are dark. Each script refuses on ``None`` and prints the resolved value in
its receipt under ``OPERATOR_FIELD``.
"""

from __future__ import annotations

import os
from typing import Mapping

SWITCH = 'BATCH_ALLOWANCE_LEGACY_PERIOD_ENABLED'
# The receipt field an operator script prints the resolved switch under.
OPERATOR_FIELD = 'legacy_period_switch'


def operator_switch(environ: Mapping[str, str] | None = None) -> str | None:
    """``'on'`` or ``'off'`` when the env sets the switch explicitly, else None.

    Only the two literal values pass. ``false``/``0``/``no``, which the service parser
    reads as on, are refused here as ambiguous.
    """
    raw = (os.environ if environ is None else environ).get(SWITCH)
    value = raw.strip().lower() if isinstance(raw, str) else ''
    return value if value in ('on', 'off') else None
