"""Every change to an existing persona's text, sources or visibility goes through ``_save``. It rereads the
persona inside the write, so what a request saw before it waited on a model decides nothing.
"""

from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional

from google.cloud.firestore_v1 import transactional

from database import marketplace_drafts
from database._client import get_firestore_client
from database.apps import apps_collection, is_creator_deletion_blocked_for_write
from models.app import GENERATED_PROMPT_MARK, PrivateSources, is_persona, sent_app_fields
from models.persona_sources import (
    EditRefused,
    description_may_be_private,
    edit_sources,
    keep_kind,
    prompt_locked,
    text_key,
)


def _save(
    persona_id: str, uid: str, plan: Callable[[Dict[str, Any]], Optional[Dict[str, Any]]]
) -> Optional[Dict[str, Any]]:
    """Reread the persona, write what ``plan`` makes of it, and return it as written.

    None if it is gone, no longer this owner's, or ``plan`` returns None.
    """
    client = get_firestore_client()
    ref = client.collection(apps_collection).document(persona_id)

    @transactional
    def save(transaction: Any) -> Optional[Dict[str, Any]]:
        current = ref.get(transaction=transaction).to_dict()
        if not isinstance(current, dict) or current.get('uid') != uid:
            return None
        if is_creator_deletion_blocked_for_write(uid, client=client, transaction=transaction):
            return None
        updates = plan(current)
        if updates is None:
            return None
        old = current.get('description') or ''
        changed = text_key(updates.get('description', old)) != text_key(old)
        # A description awaiting a rebuild is temporary. Once replaced, a form opened earlier must not restore it.
        if description_may_be_private(current) or 'description' in (current.get('persona_rebuild') or []):
            retired: List[str] = current.get('retired_descriptions') or []
            if changed and text_key(old) not in retired:
                updates['retired_descriptions'] = [*retired, text_key(old)]
        elif old and not changed and 'safe_description' not in current:
            # This write may set updated_at, after which the fields no longer show where the text came from.
            updates['safe_description'] = text_key(old)
        if current.get('approved') and marketplace_drafts.needs_persona_review(current, updates):
            current['id'] = persona_id
            updates = marketplace_drafts.stage(transaction, client, ref, current, updates)
        elif updates:
            transaction.update(ref, updates)
        return {**current, **updates, 'id': persona_id}

    return save(client.transaction())


def save_persona_edit(
    persona_id: str,
    uid: str,
    edit: Mapping[str, Any],
    *,
    requested: Optional[PrivateSources] = None,
    asked_at: Optional[datetime] = None,
    generated: Optional[Mapping[str, str]] = None,
    built_with: Optional[str] = None,
    connect: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Save an owner's edit, answer or publication. Returns the persona as written, or None if there is none.

    ``edit`` is what the client sent. ``generated`` is text a model wrote for this edit from what the answer
    ``built_with`` allows ('posts' for text built only from X posts, which any answer allows). If the answer
    in force at the write is a different one, that text is dropped and left for a rebuild. ``asked_at`` is
    when the request arrived: an answer given after that is newer than ``requested`` and stands.
    ``connect`` adds an account to those connected now. Raises ``EditRefused``, saving nothing, when the edit would
    turn the app into a persona or, under ``public_only``, rewrite a prompt Omi writes.
    """
    asked = asked_at or datetime.now(timezone.utc)

    def plan(current: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if not is_persona(current):
            return None
        fields = sent_app_fields(edit)
        keep_kind(current, fields)
        accounts = current.get('connected_accounts') or []
        if connect and connect not in accounts:
            fields['connected_accounts'] = [*accounts, connect]
        answered_at = current.get('private_sources_answered_at')
        superseded = isinstance(answered_at, datetime) and answered_at > asked
        sources = edit_sources(current, fields, None if superseded else requested, now=asked)
        choice = sources.get('private_sources') or current.get('private_sources')

        if prompt_locked(current, choice):
            prompt = fields.pop('persona_prompt', None)
            if prompt is not None and text_key(prompt) != text_key(current.get('persona_prompt') or ''):
                raise EditRefused("Omi writes this persona's prompt from public data, so it can't be edited here.")

        public_only = choice == 'public_only'
        if public_only:
            for prompt in ('persona_prompt', 'chat_prompt'):
                if GENERATED_PROMPT_MARK in (fields.get(prompt) or ''):
                    del fields[prompt]

        # A form sends back the description it was opened with. Only a different one was typed by the owner.
        typed = safe = False
        if 'description' in fields:
            key = text_key(fields['description'])
            typed = key != text_key(current.get('description') or '')
            safe = typed and key not in (current.get('retired_descriptions') or [])
            if typed and not safe and public_only:
                # Keep the current description and apply the other edits.
                typed = False
                del fields['description']
            elif not typed and 'description' in sources:
                del fields['description']

        wanted = dict(generated or {})
        before: List[str] = current.get('persona_rebuild') or []
        # Keep the owner's words. Replace only a temporary description awaiting a rebuild.
        if 'description' not in before and not description_may_be_private(current):
            wanted.pop('description', None)
        kept = wanted if built_with in ('posts', choice) else {}
        pending: List[str] = sources.get('persona_rebuild', before)
        pending = [name for name in pending if name not in kept and not (typed and name == 'description')]
        pending += [name for name in wanted if name not in kept and name not in pending]
        updates = {**sources, **fields, **kept}
        if safe or ('description' in kept and (built_with == 'posts' or choice == 'public_only')):
            updates['safe_description'] = text_key(updates['description'])
        if pending != before:
            updates['persona_rebuild'] = pending
        else:
            updates.pop('persona_rebuild', None)
        return updates

    return _save(persona_id, uid, plan)


def save_persona_build(persona: Mapping[str, Any], fields: Dict[str, Any], *, retry_prompt: bool = False) -> bool:
    """Write a refresh or rebuild, unless the owner's answer changed while it was generated.

    ``retry_prompt`` keeps a waiting prompt waiting: it was built without the persona's posts.
    """

    def plan(current: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if current.get('private_sources') != persona.get('private_sources'):
            return None
        pending: List[str] = current.get('persona_rebuild') or []
        # Text no longer waiting was supplied by the owner or a newer build meanwhile. A daily refresh replaces a
        # finished prompt, but only the one it started from.
        updates = {
            name: value
            for name, value in fields.items()
            if name in pending
            or name not in ('persona_prompt', 'description')
            or (name == 'persona_prompt' and current.get(name) == persona.get(name))
        }
        if pending:
            updates['persona_rebuild'] = [
                name for name in pending if name not in updates or (retry_prompt and name == 'persona_prompt')
            ]
        if 'description' in updates and current.get('private_sources') == 'public_only':
            updates['safe_description'] = text_key(updates['description'])
        return updates

    return _save(persona['id'], persona['uid'], plan) is not None
