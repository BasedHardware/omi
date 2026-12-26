"""Speaker grounding, generated title recognition and memory text comparison."""

import re
import unicodedata
from typing import Any, Iterable

from utils.conversations.owner_attribution import UNSPACED_CHARACTER, speaker_role_map, speaker_role_projection

OWNER_PRESENT = 'owner_present'
OWNER_UNIDENTIFIED = 'owner_unidentified'
# A short single-voice capture the owner ended themselves (``quality_levers.notes_inputs``).
OWNER_SELF_NOTE = 'owner_self_note'
MEMORY_MIN_TOKENS = 3
_WORD = re.compile(r'[^\W_]+')
_GENERIC_TITLES = frozenset(
    (
        '',
        'untitled',
        'untitled conversation',
        'conversation',
        'new conversation',
        'conversation in progress',
        'processing',
        'processing conversation',
        'recording',
        'new recording',
        'audio recording',
        'notes',
        'no title',
        'unknown',
        'discussion notes',
    )
)
_LANGUAGES = (
    'norwegian|indonesian|danish|japanese|korean|chinese|mandarin|cantonese|spanish|french|german|italian|'
    'portuguese|russian|dutch|swedish|finnish|polish|turkish|arabic|hindi|thai|vietnamese|malay|tagalog|'
    'foreign|non-english|multilingual|mixed-language'
)
_PLACEHOLDER_TITLE = re.compile(
    r'^\s*(?:recording\s*[·\-]|(?:unclear|fragmentary|unintelligible|garbled|inaudible|indistinct)\b|'
    rf'(?:{_LANGUAGES})\b.*\b(?:credits?|sign[\s-]?offs?|fragments?|phrases?|speech|audio|chatter|snippets?|'
    r'words?|greetings?|background|broadcast|lyrics|song|dialogue|exchange|remarks?|talk)\b)',
    re.IGNORECASE,
)


def tokens(text: Any) -> list[str]:
    return _WORD.findall(unicodedata.normalize('NFKC', str(text or '')).casefold())


def normalized_text(text: Any) -> str:
    """Casefolded, punctuation-stripped token string for exact-wording duplicate detection."""
    return ' '.join(tokens(text))


def long_enough_to_compare(normalized: str) -> bool:
    """Whether a normalized text has MEMORY_MIN_TOKENS words, by its spaces or with two unspaced characters as one."""
    unspaced = len(UNSPACED_CHARACTER.findall(normalized))
    words = len(UNSPACED_CHARACTER.sub(' ', normalized).split()) + unspaced // 2
    return max(words, len(normalized.split())) >= MEMORY_MIN_TOKENS


def authorized_owner_segments(segments: Iterable[Any]) -> list[Any]:
    """Segments positively authorized as the account owner by ``owner_attribution``.

    Raw or carried ``is_user`` flags without positive provenance never authorize owner perspective.
    """
    rows = list(segments)
    if not rows:
        return []
    roles = speaker_role_projection(rows) or speaker_role_map(rows)
    return [row for row in rows if roles.for_segment(row).role == 'primary_user']


def owner_state(segments: Iterable[Any]) -> str:
    """``owner_present`` only when ``owner_attribution`` positively authorizes at least one owner segment."""
    return OWNER_PRESENT if authorized_owner_segments(segments) else OWNER_UNIDENTIFIED


def placeholder_title(title: Any) -> bool:
    text = str(title or '')
    return ' '.join(tokens(text)) in _GENERIC_TITLES or bool(_PLACEHOLDER_TITLE.search(text))


_USER_PREFIX = re.compile(r'^\s*the\s+user\b', re.IGNORECASE)


def refers_to_the_user(content: Any) -> bool:
    """True when an extracted memory explicitly opens with the generic 'The User' subject."""
    return bool(_USER_PREFIX.match(str(content or '')))


def outline_owner_rule(state: str) -> str:
    if state == OWNER_PRESENT:
        return (
            'Speaker grounding: ME lines are the wearer — use "you" or "your" naturally for ME lines, never the '
            'literal phrases "the owner" or "The User". Bind "you", "your" and the wearer\'s name strictly to '
            'ME lines; never attribute another speaker\'s claims, plans or roles to "you", even when that speaker '
            'dominates the stretch.'
        )
    return (
        'Speaker grounding: no line in this stretch is recognised as the wearer (there is no ME line). Never write '
        '"you", "your", "yourself", "the owner", "The User" or the wearer\'s name in any title or line. Use neutral '
        'third-person or topic-led phrasing ("A speaker explains...", "Discussion of...") instead of guessing who '
        'the wearer is.'
    )


def notes_owner_rule(state: str) -> str:
    if state == OWNER_SELF_NOTE:
        return (
            'SPEAKER GROUNDING: the account owner ended this short single-voice capture themselves, so treat it as '
            'the owner\'s own note: use "you" or "your" naturally, never the literal phrases "the owner", "the '
            'account owner" or "The User", and treat a first-person request such as "remind me to ..." as the '
            'owner\'s task.'
        )
    if state == OWNER_PRESENT:
        return (
            'SPEAKER GROUNDING: use "you", "your" or the bound name naturally for speech marked as the account owner, '
            'never the literal phrases "the owner", "the account owner" or "The User". Never attribute claims, plans '
            'or roles from other speaker clusters to the wearer.'
        )
    return (
        'SPEAKER GROUNDING: no transcript segment is attributed to the account owner. In the title, overview, '
        'gist and sections never write second person ("you", "your"), "the owner", "The User" or the account '
        'owner\'s name. Use neutral third-person or topic-led phrasing.'
    )
