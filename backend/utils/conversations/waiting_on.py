"""Verify promises from one known contact to the account owner in ordinary one-shot notes."""

import hashlib
import json
import re

from config.action_item_extraction_policy import clearly_status, named_person, normalized_name, waiting_on_enabled
from config.conversations_v3 import owner_perspective_guard_enabled
from utils.conversations.owner_attribution import speaker_role_map
from utils.conversations.relevance_rules import transcript_word_count
from utils.conversations.v3.policy import field


def eligible(conversation):
    return (
        waiting_on_enabled()
        and owner_perspective_guard_enabled()
        and field(conversation, 'kind') in (None, 'conversation')
        and field(conversation, 'content_kind') not in ('media', 'noise')
        and field(conversation, 'source') != 'desktop'
    )


def contact_for_notes(conversation, people, prefix, inputs):
    """Decide before the notes cache lookup, using only the already resolved speakers."""
    if not eligible(conversation) or not inputs.get('quality_rules') or not people:
        return None
    if (
        inputs.get('task_intelligence_capture')
        or prefix.call_identity_ambiguous
        or inputs.get('roster') is not None
        or inputs.get('desktop_meeting_capture')
        or inputs.get('screen_frames')
        or len(inputs.get('capture_sources') or ()) > 1
    ):
        return None
    from utils.llm.notes_agent_policy import AGENT_MIN_WORDS

    if transcript_word_count(prefix.shaped_context or prefix.context) >= AGENT_MIN_WORDS:
        return None
    roles = speaker_role_map(
        conversation.transcript_segments,
        resolution_available=field(field(conversation, 'speaker_resolution'), 'status') != 'unavailable',
    )
    if len(roles.clusters) != 2 or {r.role for r in roles.roles} != {'primary_user', 'other'}:
        return None
    contact_ids = {r.person_id for r in roles.roles if r.role == 'other'}
    if len(contact_ids) != 1 or any(r.role == 'unknown' for r in roles.clusters.values()):
        return None
    name = next((p.name for p in people if p.id in contact_ids), None)
    if not named_person(name) or normalized_name(name) == normalized_name(prefix.account_owner_name):
        return None
    if normalized_name(name) not in {normalized_name(label) for _, label in prefix.speaker_names}:
        return None
    return ' '.join(name.split())


def promise_shaped(item):
    return (
        item.capture_owner == 'other' and item.capture_kind == 'clear_commitment' and item.concrete_deliverable is True
    )


def evidence_hash(conversation, items):
    """Keep the deferred writer tied to the verified turns, excluding mutable completion and task links."""
    fields = (
        'id',
        'text',
        'speaker_id',
        'speaker_id_scope',
        'person_id',
        'is_user',
        'speaker_label_source',
        'speaker_identity_status',
        'speaker_match_source',
    )
    turns = [[field(row, key) for key in fields] for row in conversation.transcript_segments]
    claims = [[i.owner_name, i.description, i.source_segment_ids] for i in items if promise_shaped(i)]
    inputs = [field(conversation, key) for key in ('kind', 'source', 'content_kind')]
    inputs.append(field(field(conversation, 'speaker_resolution'), 'status'))
    return hashlib.sha256(json.dumps(['one-to-one', inputs, turns, claims], default=str).encode()).hexdigest()


_RECIPIENT = re.compile(
    r"\b(?:to|for|send|email|give|bring|forward|show|deliver|get|ship|text|mail|hand|share with)\s+you\b"
    r"|(?:给|向|交予|交付|发|送|传)(?:你|您)(?![们的])"
)
_UNCERTAIN = re.compile(
    r"[?？]|\b(?:not|never|maybe|might|perhaps|possibly|cannot|could|if|try to)\b|n['’]t\b"
    r"|不会|不发|不能|无法|可能|也许|如果|不一定|试试"
)


def prepare_promises(structured, conversation, contact):
    """A fresh one-shot reply may earn a proof. A cached reply can only reuse its own."""
    if not any(item.capture_owner == 'other' for item in structured.action_items):
        return
    if not getattr(structured, '_waiting_on_prompted', False):
        proof = getattr(structured, '_waiting_on_input_hash', None)
        if not proof or proof != evidence_hash(conversation, structured.action_items):
            structured._waiting_on_input_hash = None
            structured.action_items = [item for item in structured.action_items if item.capture_owner != 'other']
        return
    segments = conversation.transcript_segments
    turns = {s.id: (index, s) for index, s in enumerate(segments) if s.id}
    name = normalized_name(contact)

    def grounded(item):
        if item.capture_owner != 'other':
            return True
        ids = item.source_segment_ids or ()
        if len(turns) != len(segments) or len(ids) != 2 or any(sid not in turns for sid in ids):
            return False
        start, offer = turns[ids[0]]
        reply, owner = turns[ids[1]]
        if offer.is_user or not owner.is_user or abs(start - reply) != 1:
            return False
        text = normalized_name(offer.text)
        if _UNCERTAIN.search(text) or not _RECIPIENT.search(text):
            return False
        if (
            not promise_shaped(item)
            or normalized_name(item.owner_name) != name
            or name not in normalized_name(item.description)
        ):
            return False
        if item.completed or item.candidate_action in ('update', 'complete') or clearly_status(item.description):
            return False
        if item.reminder_intent and field(item.reminder_intent, 'kind') != 'waiting_on':
            return False
        item.target_task_id = None
        item.owner_name = contact
        item.reminder_intent = None
        return True

    structured.action_items = [item for item in structured.action_items if grounded(item)]
    if any(promise_shaped(item) for item in structured.action_items):
        structured._waiting_on_input_hash = evidence_hash(conversation, structured.action_items)
