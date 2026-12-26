"""Cheap conservative similarity for automatic refresh only; no provider calls."""

import os
import re
from hashlib import shake_128
from struct import unpack

from config.action_item_identity_key import identity_key

_FILLER = {'a', 'an', 'the', 'please', 'to'}
_VERBS = {'email': 'send', 'share': 'send', 'deliver': 'send', 'purchase': 'buy', 'telephone': 'call'}
_SENSITIVE = {'not', 'never', 'without', 'and', 'or', 'from', 'before', 'after'}
_CODE_WORDS = {'code', 'password', 'token', 'identifier', 'secret'}
_ELABORATION = {'final', 'latest', 'updated', 'revised'}


def tokens(description: object) -> frozenset[str]:
    words = re.findall(r"(?:(?<!\w)-(?=\d))?[\w]+(?:[-'.][\w]+)*", identity_key(description))
    if words:
        words[0] = _VERBS.get(words[0], words[0])
    return frozenset(word for word in words if word not in _FILLER)


def near_duplicate(left: object, right: object) -> bool:
    if identity_key(left) and identity_key(left) == identity_key(right):
        return True
    a, b = tokens(left), tokens(right)
    return near_duplicate_tokens(a, b)


def extends_tokens(a: frozenset[str], b: frozenset[str]) -> bool:
    """Whether one text says all of the other and at most adds words. Alone this does not make them one task."""
    if not a or not b:
        return False
    # Preserve numbers, codes, negation, conjunctions and directional/time qualifiers.
    # Task titles containing codes use exact identity only (case and punctuation matter).
    if (a | b) & _CODE_WORDS:
        return False
    guarded = lambda words: {w for w in words if w in _SENSITIVE or any(c.isdigit() for c in w)}
    if guarded(a) != guarded(b):
        return False
    # Substituting a recipient, object or action is not a paraphrase, even when
    # most words match. Only reordering, known verb variants and small additions
    # qualify. In particular token_set_ratio's subset=100 would be too permissive.
    return a <= b or b <= a


def core_tokens(words: frozenset[str]) -> frozenset[str]:
    """Near duplicates have the same ones, so comparing these first is a cheap way to tell most texts apart."""
    return words - _ELABORATION


def near_duplicate_tokens(a: frozenset[str], b: frozenset[str]) -> bool:
    """Compare cached token sets; exact identities are checked separately by the planner."""
    if not extends_tokens(a, b) or (a ^ b) - _ELABORATION:
        return False
    return len(a & b) / len(a | b) >= 0.8


def letter_pairs(description: object) -> frozenset[str]:
    text = re.sub(r'\W+', ' ', identity_key(description)).strip()
    text = ' '.join(word for word in text.split() if word not in _FILLER) or text
    return frozenset(text[i : i + 2] for i in range(max(1, len(text) - 1))) - {''}


def likeness(a: frozenset[str], b: frozenset[str]) -> float:
    """0 to 1: how many letter pairs two texts share. Needs no word breaks, so it works for Japanese or Thai too."""
    return 2 * len(a & b) / (len(a) + len(b)) if a and b else 0.0


def sketch(description: object, salt: str) -> bytes:
    """32-byte MinHash of the letter pairs, keyed with the server's secret."""
    key = f"task-sketch:{os.environ['ENCRYPTION_SECRET']}:{salt}:"
    hashed = [unpack('>32Q', shake_128((key + two).encode()).digest(256)) for two in letter_pairs(description)]
    return bytes(min(column) & 255 for column in zip(*hashed))


def sketch_likeness(a: bytes, b: bytes) -> float:
    """About the ``likeness`` of the two texts. Unlike ones too have one byte in 256 in common."""
    shared = max(0.0, (sum(x == y for x, y in zip(a, b)) / 32 - 1 / 256) / (1 - 1 / 256))
    return 2 * shared / (1 + shared)
