"""L1 memory-extraction admission: do not pay for a row that cannot yield a memory.

Two deterministic verdicts, both already computed by the server without a model:

- ``noise``: the row is noise on Home. A server minimum, a media/noise content
  kind, or a row the relevance rules already settled as content-free. Nothing in
  it is worth a memory.
- ``short_owner_speech``: the owner spoke fewer than ``L1_MIN_OWNER_WORDS``
  words. "Thank you." yields no memory.

The word floor is lower for what a person says on their first day with Omi: the
first recording is usually one or two sentences, and answering it with no memory
is what a new owner sees.

Unknown owner attribution is never evidence of owner absence: a row whose owner
cannot be identified still extracts.

Kill switch: ``EPISODE_COMPOSER_REUSE`` (default on). An explicit false
word restores one L1 call per processed conversation.

Two memory guards live beside it, each default on with its own kill switch:

- ``MEMORY_SOURCE_GUARD_ENABLED``: a ``voice_work`` card (dictation to agents,
  design specs) yields no personal memory; a candidate that names no person and
  prescribes ("the game should...") is dropped; a residence, origin, tenure,
  employer, age or marital fact needs two transcript segments, or one owner
  segment of at least three seconds.
- ``MEMORY_CLAIM_DEDUPE_ENABLED``: a candidate that restates, or changes only the
  number in, a claim already in the owner's recent memories is dropped.

``MEMORY_BIOGRAPHY_GUARD_ENABLED`` (default on) widens the first guard: a
biographical claim about the owner (the facts above plus education, vehicle or
property, company and personal insurance) heard in one segment that is not the
owner's is dropped at any length. It also adds the joke, self-introduction and
insurance rules to the L1 prompt, writes learned company and product spellings
over misheard ones, and compares "last did X N years ago" claims.

``MEMORY_L1_OWNER_INFERENCE_ENABLED`` (default on; false restores the previous
messages): when no voice carries the owner label, the L1 call judges from the
conversation which speaker is the owner instead of treating every first-person
statement as unattributed. Labelled, weakly labelled and imported sources are
unchanged.
"""

from __future__ import annotations

from config.refactor_modes import default_on

COMPOSER_REUSE_ENV = 'EPISODE_COMPOSER_REUSE'

# Owner words below this cannot carry a durable fact. 30 sits above the 12-word
# notes floor (``NOTES_MIN_WORDS`` / ``WORD_FLOOR``), so a row that reaches L1
# already has notes, and well below the 100-word keep shortcut
# (``KEEP_WORD_COUNT``) where the model is never asked. At a normal speaking
# rate 30 words is 12-15 seconds: the shortest span that can state a fact about
# the owner rather than an acknowledgement.
L1_MIN_OWNER_WORDS = 30

# First day after sign-up. "My dog is called Pepper" is five words and a fact;
# the 12-word notes floor and the noise verdict still apply to the whole row.
L1_FIRST_DAY_MIN_OWNER_WORDS = 5
L1_FIRST_DAY_SECONDS = 24 * 60 * 60


def noise_skip_enabled() -> bool:
    """Kill switch: skip L1 for noise rows and short owner speech. On unless explicitly false."""
    return default_on(COMPOSER_REUSE_ENV)


MEMORY_SOURCE_GUARD_ENV = 'MEMORY_SOURCE_GUARD_ENABLED'
MEMORY_CLAIM_DEDUPE_ENV = 'MEMORY_CLAIM_DEDUPE_ENABLED'
MEMORY_BIOGRAPHY_GUARD_ENV = 'MEMORY_BIOGRAPHY_GUARD_ENABLED'


def memory_source_guard_enabled() -> bool:
    """Kill switch: voice-work skip, spec drop and identity corroboration. On unless explicitly false."""
    return default_on(MEMORY_SOURCE_GUARD_ENV)


def memory_claim_dedupe_enabled() -> bool:
    """Kill switch: drop restated or number-changed claims of recent memories. On unless explicitly false."""
    return default_on(MEMORY_CLAIM_DEDUPE_ENV)


def memory_biography_guard_enabled() -> bool:
    """Kill switch: owner evidence for biographical claims and the L1 fidelity rules. On unless explicitly false."""
    return default_on(MEMORY_BIOGRAPHY_GUARD_ENV)


MEMORY_L1_OWNER_INFERENCE_ENV = 'MEMORY_L1_OWNER_INFERENCE_ENABLED'


def memory_l1_owner_inference_enabled() -> bool:
    """Kill switch: the extraction call judges the owner when no voice is labelled. On unless explicitly false."""
    return default_on(MEMORY_L1_OWNER_INFERENCE_ENV)
