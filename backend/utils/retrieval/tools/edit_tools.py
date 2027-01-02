"""Shared user-requested edits; domain services remain the mutation authority."""

from utils.conversations import history_gate, search_disclosure
from utils.conversations.retry_unreadable import UNREADABLE
from utils.conversations.summary_selection import select_primary_summary
from utils.conversations.layer import read_product as read_product_conversation
from datetime import datetime, timezone
from typing import Any, Dict, Optional, cast

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from database import conversations, users
from database._client import get_data_plane_firestore_client
from utils.memory.memory_service import MemoryService
from utils.memory.memory_system import MemorySystem
from utils.memory.canonical_memory_adapter import read_canonical_memory_item
from database import chat_edits
from database.chat_edits import envelope
from utils.messaging.undo import record_write
from utils.mcp_server.handlers import other as mcp_people
from utils.retrieval.turn_refs import resolve_edit_ref, tool_error


def _configurable(config: Any) -> Dict[str, Any]:
    # Runtime callers may pass a non-dict despite the RunnableConfig annotation (#23408).
    return (config.get('configurable') if isinstance(config, dict) else None) or {}


def owner(config):
    config = config or {}
    configurable = config.get('configurable') if isinstance(config, dict) else None
    uid = (configurable or {}).get('user_id')
    if not uid:
        raise PermissionError('Authenticated owner required')
    return uid


@tool
def update_conversation(
    conversation_id: Optional[str] = None,
    correction: Optional[str] = None,
    title: Optional[str] = None,
    overview: Optional[str] = None,
    summary: Optional[str] = None,
    *,
    config: RunnableConfig,
) -> str:
    """Apply an undoable conversation edit only when the user requests or confirms it.

    Pass summary to rewrite the summary body (overview is an alias), title to rename it.
    Omit conversation_id for the attachment, otherwise use an owned ref read this turn.
    Optional correction records the user's note for reprocessing. Never edit transcripts or delete.
    """
    uid = owner(config)
    configurable = _configurable(config)
    conversation_id, error = resolve_edit_ref(
        configurable,
        'conversations',
        conversation_id,
        parameter='conversation_id',
        default_to_attachment=True,
    )
    if error:
        return error
    assert conversation_id is not None
    if 'verified_attachment' in configurable and not configurable['verified_attachment']:
        return tool_error('conversation_unavailable', 'The attached conversation is unavailable.')
    if summary is not None and overview is not None and summary.strip() != overview.strip():
        return tool_error('conflicting_summary', 'Pass summary or overview, or give them the same value.')
    overview = summary if summary is not None else overview
    correction = (correction or '').strip() or 'User-requested edit'
    if len(correction) > 2000 or (title is None and overview is None):
        return tool_error('invalid_correction', 'Provide a title or summary and at most 2000 characters of correction.')
    if title is not None and (not title.strip() or len(title) > 300):
        return tool_error('invalid_title', 'Title must contain 1 to 300 characters.')
    if overview is not None and (not overview.strip() or len(overview) > 20000):
        return tool_error('invalid_overview', 'Overview must contain 1 to 20000 characters.')
    row = read_product_conversation(conversations.get_conversation, uid, conversation_id)
    if not row or row.get('deleted'):
        return tool_error('conversation_not_found', 'Conversation not found for the authenticated owner.')
    if row.get('is_locked') or history_gate.hides(uid, row):
        return tool_error('conversation_locked', 'Conversation is locked and cannot be edited.')
    try:
        if not search_disclosure.whole(uid, conversation_id, row):
            return tool_error('conversation_unavailable', 'This conversation cannot be edited.')
    except UNREADABLE:
        return tool_error('conversation_unavailable', 'Conversation temporarily unavailable. Please retry.')
    # Undo snapshots cover first-party notes only. Editing the hidden overview would leave
    # the displayed app summary unchanged while returning a misleading success receipt.
    if overview is not None and select_primary_summary(row).kind == 'app':
        return tool_error(
            'app_summary_not_editable',
            'Chat cannot edit this app-generated summary. Offer the rewritten text in the reply instead.',
        )
    try:
        before = cast(Dict[str, Any], chat_edits.snapshot(uid, 'conversation', conversation_id))
    except UNREADABLE:
        return tool_error('conversation_unavailable', 'Conversation temporarily unavailable. Please retry.')
    observed = conversations.prepare_conversation_for_read(cast(Dict[str, Any], chat_edits.decode(before)), uid) or {}
    structured = dict(observed.get('structured') or {})
    notes = list(observed.get('user_corrections') or [])
    corrected_at = datetime.now(timezone.utc).isoformat()  # not-model-facing: persisted edit metadata
    notes.append({'note': correction, 'at': corrected_at})
    if len(notes) > 100:
        return tool_error('correction_limit_reached', 'Conversation correction note limit reached (100).')
    patch: Dict[str, Any] = {'user_corrections': notes}
    if title is not None:
        structured['title'] = title.strip()
        patch['user_title'] = title.strip()
        patch['summary_due_at'] = None
    if overview is not None:
        structured['overview'] = overview.strip()
        structured['sections'] = []  # As the edit screen does: shared pages show sections before the overview.
        patch['user_overview'] = overview.strip()
        patch['summary_due_at'] = None
    patch['structured'] = structured
    try:
        after = conversations.update_conversation_chat(uid, conversation_id, before, patch)
    except UNREADABLE:
        return tool_error('conversation_unavailable', 'Conversation temporarily unavailable. Please retry.')
    receipt = 'Title → ' + title.strip() if title is not None else 'Summary updated'
    record_write(uid, 'conversation', conversation_id, envelope(before, 'Conversation'), envelope(after, receipt))
    return receipt


@tool
def rename_person(person_id: str, name: str, *, config: RunnableConfig) -> str:
    """Rename a person only when the user asks or confirms a proposed correction.

    Retrieve the owned person ID first. Reuses the MCP rename implementation,
    retaining the previous name as an alias. Undo restores the prior name and aliases.
    """
    uid = owner(config)
    configurable = _configurable(config)
    resolved_id, error = resolve_edit_ref(configurable, 'people', person_id, parameter='person_id')
    if error:
        return error
    assert resolved_id is not None
    person_id = resolved_id
    clean_name = str(name or '').strip()
    if not clean_name or len(clean_name) > 100:
        return tool_error('invalid_name', 'Person name must contain 1 to 100 characters.')
    if not users.get_person(uid, person_id):
        return 'Error: person not found.'
    before = chat_edits.snapshot(uid, 'person', person_id)
    write_state = {'before': before}
    result = mcp_people.rename_person(
        uid, {'person_id': person_id, 'name': clean_name}, expected_chat_state=write_state
    )
    after = write_state['after']
    summary = 'Name → ' + result['person']['name']
    record_write(uid, 'person', person_id, envelope(before, 'Person'), envelope(after, summary))
    return summary


@tool
def edit_memory(memory_id: str, content: str, *, config: RunnableConfig) -> str:
    """Edit a saved memory only when the user asks or confirms a proposed correction.

    Retrieve the owned memory ID first. Uses the same MemoryService method as MCP,
    preserving canonical correction history. Returns a structured undo receipt.
    """
    uid = owner(config)
    configurable = _configurable(config)
    resolved_id, error = resolve_edit_ref(configurable, 'memories', memory_id, parameter='memory_id')
    if error:
        return error
    assert resolved_id is not None
    memory_id = resolved_id
    if not content.strip() or len(content) > 20000:
        return 'Error: memory content must contain 1 to 20000 characters.'
    db = get_data_plane_firestore_client()
    before = read_canonical_memory_item(uid, memory_id, db_client=db)
    if before is None or before.uid != uid or (before.promotion or {}).get('chat_deleted'):
        return 'Error: memory not found.'
    service = MemoryService(db_client=db)
    updated = service.update_external_memory_content(
        uid, memory_id, content, memory_system=MemorySystem.CANONICAL, consumer='chat', operation='chat_memory_edit'
    )
    target_id = updated.id
    after = read_canonical_memory_item(uid, target_id, db_client=db)
    if after is None:
        raise RuntimeError('Memory edit readback unavailable')
    record_write(uid, 'memory_edit', target_id, before.model_dump(mode='json'), after.model_dump(mode='json'))
    return 'Memory updated: ' + (after.content or '')


@tool
def delete_memory(memory_id: str, *, config: RunnableConfig) -> str:
    """Remove a memory from current knowledge only when the user asks or confirms.

    Retrieve the owned memory ID first. This is reversible removal, preserving
    canonical history; it is not permanent privacy erasure. Use app privacy
    controls for permanent erasure. Returns a structured undo receipt.
    """
    uid = owner(config)
    configurable = _configurable(config)
    resolved_id, error = resolve_edit_ref(configurable, 'memories', memory_id, parameter='memory_id')
    if error:
        return error
    assert resolved_id is not None
    memory_id = resolved_id
    db = get_data_plane_firestore_client()
    before = read_canonical_memory_item(uid, memory_id, db_client=db)
    if before is None or before.uid != uid or (before.promotion or {}).get('chat_deleted'):
        return 'Error: memory not found.'
    after = MemoryService(db_client=db).remove_chat_memory(uid, memory_id)
    record_write(uid, 'memory_deleted', memory_id, before.model_dump(mode='json'), after.model_dump(mode='json'))
    return 'Memory removed from current knowledge (history preserved).'
