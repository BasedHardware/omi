"""Flag keys that must never get a rule. The one list: the flag store's writer, ``scripts/omi_flags.py``
and ``scripts/posthog_flag_sync.py`` all refuse these keys through ``refuse_rule``.

The app removes recordings only when one of these flags resolves to an explicit false. With no rule nothing
resolves and every recording stays. Any rule, even an inactive or partial one, resolves to false on every
phone outside it (``utils/omi_flags.py``). Deleting a rule for these keys stays allowed.

Standard library only: repository scripts import this without the backend environment.
"""

REFUSED_FLAG_RULES = {
    'orphan_audio_reclaim_off': 'false lets the app remove unlisted recordings older than 67 days',
    # This refusal may be lifted after 2027-01-31, by a code change here.
    'synced_audio_retention_existing_off': (
        'false lets the app remove its copies of recordings 7 days after upload; '
        'may be lifted after 2027-01-31 by a code change'
    ),
}


class RefusedFlagRuleError(ValueError):
    """A rule for this key would let phones remove recordings; nothing was written."""


def refuse_rule(key: str) -> None:
    """Raise when ``key`` must not get a rule."""
    if key in REFUSED_FLAG_RULES:
        raise RefusedFlagRuleError(
            f'{key}: refused, a rule for this key would let phones remove recordings. Any rule, even an inactive '
            f'or partial one, reads as false on the phones outside it, and {REFUSED_FLAG_RULES[key]}. '
            'See backend/config/refused_flag_rules.py'
        )
