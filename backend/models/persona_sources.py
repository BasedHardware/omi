"""What a persona may be built from, and the writes that keep to the owner's answer.

Fields on the persona document:

- ``private_sources``: ``allowed`` or ``public_only``. Absent means there is no recorded source choice
  or default for this persona.
- ``private_sources_answered_at``: set only by the owner's own answer. A persona published by a client
  that cannot ask gets ``public_only`` without it, so the owner can still be asked later.
- ``persona_rebuild``: generated fields that must still be rebuilt from the allowed sources.
- ``safe_description`` records the hash of an owner-written description or one built from public sources.
- ``retired_descriptions`` tracks replaced descriptions by hash so a repeated value is omitted from
  ``public_only`` edits.

An app gets the persona capability when it is created, or never: ``keep_kind`` holds every edit to that.
"""

import hashlib
from datetime import datetime, timezone
from typing import Any, Dict, List, Mapping, Optional

from models.app import GENERATED_PROMPT_MARK, PrivateSources, is_persona, runs_as_persona


class EditRefused(Exception):
    """An edit that saves nothing. The message is a sentence for the owner."""


def keep_kind(app: Mapping[str, Any], edit: Dict[str, Any]) -> None:
    """Put the persona capability back into ``edit`` if it leaves it out: the phone app drops it from every save.

    Raises ``EditRefused`` if the edit adds the capability. The category may change.
    """
    if runs_as_persona({**app, **edit}) == runs_as_persona(app):
        return
    if not runs_as_persona(app):
        raise EditRefused("This app can't be turned into a persona. Create a persona instead.")
    edit['capabilities'] = [*edit['capabilities'], 'persona']


def omi_writes_prompt(persona: Mapping[str, Any]) -> bool:
    """Whether Omi writes this persona's prompt from its owner's data.

    Check the connected accounts, pending rebuilds and the heading Omi adds to generated prompts.
    A temporary prompt awaiting a rebuild has no heading.
    """
    return (
        'omi' in (persona.get('connected_accounts') or [])
        or 'persona_prompt' in (persona.get('persona_rebuild') or [])
        or GENERATED_PROMPT_MARK in (persona.get('persona_prompt') or '')
    )


def prompt_locked(persona: Mapping[str, Any], choice: Optional[PrivateSources]) -> bool:
    """Use the stored prompt and the source choice in force for this edit."""
    return choice == 'public_only' and omi_writes_prompt(persona)


def _description_made_elsewhere(persona: Mapping[str, Any]) -> bool:
    """Whether the personas website or an X sign-up wrote the description, from a public profile, and nothing changed it.

    Only the website stores ``avatar`` at the top level, and only an X sign-up stores no ``email``. Every write that
    generates a description from memories sets ``updated_at``, or records ``safe_description``.
    """
    return (
        not persona.get('updated_at')
        and 'safe_description' not in persona
        and not omi_writes_prompt(persona)
        and (isinstance(persona.get('avatar'), str) or 'email' not in persona)
    )


def description_may_be_private(persona: Mapping[str, Any]) -> bool:
    """Whether a public-only choice calls for a new description.

    Keep descriptions with a matching source record or an unchanged public profile.
    The category alone does not trigger a rewrite.
    """
    description = persona.get('description')
    built_as_persona = runs_as_persona(persona) or persona.get('persona_prompt') or persona.get('connected_accounts')
    return (
        bool(built_as_persona and description)
        and persona.get('safe_description') != text_key(description or '')
        and not _description_made_elsewhere(persona)
    )


def built_from_omi(persona: Mapping[str, Any]) -> bool:
    """Whether to show the source choice for this persona in the owner's settings."""
    return is_persona(persona) and (
        omi_writes_prompt(persona)
        or description_may_be_private(persona)
        or bool(persona.get('persona_rebuild') or persona.get('retired_descriptions'))
    )


def short_persona_prompt(name: str) -> str:
    """Stands in until a rebuild finishes, and for anyone but the owner. Holds nothing but the persona's name."""
    return (
        f'You are {name} AI, a persona created by {name}. Be friendly and brief. '
        f'You have no facts about {name} yet: say so when asked, and never make any up.'
    )


def short_persona_description(name: str) -> str:
    return f"{name}'s AI persona."


def text_key(text: str) -> str:
    """Identifies a description however a form trimmed or re-wrapped it, without storing the text."""
    return hashlib.sha256(' '.join(text.split()).encode()).hexdigest()


def sources_updates(
    persona: Mapping[str, Any], requested: Optional[PrivateSources], *, now: Optional[datetime] = None
) -> Dict[str, Any]:
    """The write that records an answer, or the default for a client that did not ask.

    A narrower choice takes effect in this same write: the generated text is replaced at once and rebuilt
    afterwards, so it does not depend on the rebuild finishing. An app without the persona capability has no
    use for a rebuild and keeps the replacement.
    Selecting public sources again also replaces a prompt with the generated heading.
    """
    stored = persona.get('private_sources')
    choice = requested or stored or 'public_only'
    updates: Dict[str, Any] = {'private_sources': choice}
    if requested:
        updates['private_sources_answered_at'] = now or datetime.now(timezone.utc)
    rebuild: List[str] = []
    changes_prompt = omi_writes_prompt(persona) and choice != stored
    if choice == 'public_only':
        name = persona.get('name') or 'Omi'
        if changes_prompt or (requested and GENERATED_PROMPT_MARK in (persona.get('persona_prompt') or '')):
            updates['persona_prompt'] = short_persona_prompt(name)
            rebuild.append('persona_prompt')
        if GENERATED_PROMPT_MARK in (persona.get('chat_prompt') or ''):
            updates['chat_prompt'] = None
        if description_may_be_private(persona):
            updates['description'] = short_persona_description(name)
            updates['safe_description'] = text_key(updates['description'])
            rebuild.append('description')
    elif stored == 'public_only' and changes_prompt:
        rebuild.append('persona_prompt')
    if rebuild and runs_as_persona(persona):
        pending: List[str] = persona.get('persona_rebuild') or []
        updates['persona_rebuild'] = [*pending, *(name for name in rebuild if name not in pending)]
    return updates


def edit_sources(
    persona: Mapping[str, Any],
    updates: Mapping[str, Any],
    requested: Optional[PrivateSources] = None,
    *,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """What an edit changes about the persona's sources: the owner's answer, or the default when the edit
    publishes the persona, or connects Omi to a public one, without an answer."""
    after = {**persona, **updates}
    connects_omi = 'omi' in (after.get('connected_accounts') or []) and 'omi' not in (
        persona.get('connected_accounts') or []
    )
    unasked = not after.get('private') and (
        persona.get('private') or (connects_omi and not persona.get('private_sources'))
    )
    if not requested and not unasked:
        return {}
    return sources_updates({**persona, 'name': after.get('name')}, requested, now=now)
