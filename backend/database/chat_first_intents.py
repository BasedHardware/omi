"""Collection names and identities of the retired Chat-first proactive intent store.

Nothing writes proactive intents any more. The names stay for the rows that are
still stored: health counts and the synthetic E2E fixture read them.
"""

import hashlib

INTENTS_COLLECTION = 'chat_first_proactive_intents'
DEFERRALS_COLLECTION = 'chat_first_deferrals'
STATE_COLLECTION = 'chat_first_proactive_state'
DELIVERY_ATTEMPTS_COLLECTION = 'chat_first_delivery_attempts'
DEAD_LETTERS_COLLECTION = 'chat_first_dead_letters'
BUDGET_DOCUMENT = 'budget'


def _stable_id(prefix: str, *parts: object) -> str:
    raw = '\x1f'.join(str(part) for part in parts).encode('utf-8')
    return f'{prefix}_{hashlib.sha256(raw).hexdigest()[:32]}'


def proactive_intent_id(
    uid: str,
    *,
    account_generation: int,
    source_key: str,
    continuity_key: str,
) -> str:
    """Return the canonical durable ID for one proactive intent identity."""

    return _stable_id('cfi', uid, account_generation, source_key, continuity_key)


def proactive_deferral_id(uid: str, *, account_generation: int, continuity_key: str) -> str:
    """Return the canonical durable ID for one deferred question identity."""

    return _stable_id('cfd', uid, account_generation, continuity_key)
