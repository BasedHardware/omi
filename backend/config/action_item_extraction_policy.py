"""Conservative, IO-free guards for model-extracted tasks (never stored user tasks)."""

import re
import unicodedata

WAITING_ON_ENV = 'ACTION_ITEM_WAITING_ON_ENABLED'


def waiting_on_enabled() -> bool:
    """Keep a named person's commitment to the owner as a task marked ``waiting_on``. Off unless set true."""
    from config.refactor_modes import default_off

    return default_off(WAITING_ON_ENV)


def normalized_name(value: object) -> str:
    return ' '.join(unicodedata.normalize('NFKC', value).casefold().split()) if isinstance(value, str) else ''


UNKNOWN_OWNERS = {
    '',
    'unknown',
    'unknown owner',
    'unknown person',
    'unassigned',
    'unspecified',
    'not specified',
    'none',
    'n/a',
    '?',
    'someone',
    'one speaker',
    'another speaker',
}
OWNER_ALIASES = {'user', 'the user', 'me', 'myself', 'i', 'account owner'}


def _given_name(name: str) -> str:
    token = name.split()[0] if name else ''
    token = re.sub(r'^\W+|\W+$', '', token)
    token = re.sub(r"['’]s$", '', token)
    return ''.join(char for char in token if not unicodedata.category(char).startswith('P'))


def clearly_other_owner(owner_name: object, profile_name: str | None) -> bool:
    name = normalized_name(owner_name)
    profile = normalized_name(profile_name)
    if name in UNKNOWN_OWNERS | OWNER_ALIASES or not profile:
        return False
    if re.fullmatch(r'(?:speaker|spk)\s*\d+', name):
        return False
    # STT surnames and initials are unreliable. Prefer keeping a stray task over
    # losing the owner's commitment; only a different given name is a rejection.
    owner_given, profile_given = _given_name(name), _given_name(profile)
    return bool(owner_given and profile_given and owner_given != profile_given)


_ANONYMOUS = re.compile(
    r'\b(?:speaker|spk|person|participant|caller|guest|someone|somebody|unknown|unnamed)\b|\d|^(?:说话人|发言人|说话者|未知|匿名)'
)
_DESCRIPTIVE_LEADS = {'a', 'an', 'the', 'my', 'our', 'your', 'his', 'her', 'their', 'other', 'another', 'some'}


def named_person(owner_name: object) -> bool:
    """A person's name, not a diarization label ("Speaker A", "SPEAKER_00") or a description ("a speaker")."""
    name = normalized_name(owner_name).replace('_', ' ')
    return (
        bool(name)
        and len(owner_name) <= 120
        and name not in UNKNOWN_OWNERS | OWNER_ALIASES | {'you', 'others'}
        and name.split()[0] not in _DESCRIPTIVE_LEADS
        and not _ANONYMOUS.search(name)
        and any(char.isalpha() for char in name)
        and all(char.isalpha() or char in " .-’'·" or unicodedata.category(char).startswith('M') for char in name)
    )


_STATUS = re.compile(
    r'^(?:User|The user|[A-Z][\w\'-]*(?: [A-Z][\w\'-]*){0,2}) '
    r'(?:is|are|was|were) (?:(?:currently|already|still) )?'
    r'(?:testing|working|using|trying|reviewing|waiting|checking|planning|considering|developing)\b'
)
_IMPERATIVES = {'check', 'ensure', 'confirm', 'verify', 'ask', 'tell', 'remind', 'see', 'find'}


def clearly_status(description: object) -> bool:
    if not isinstance(description, str):
        return False
    text = ' '.join(description.split())
    if not text or text.split()[0].casefold() in _IMPERATIVES:
        return False
    return bool(_STATUS.match(text))
