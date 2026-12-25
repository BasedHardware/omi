"""Facts and decisions a connected AI saves for the user, and the user's control over them.

An AI cannot be trusted to know whose words it is saving: a web page or an email it read may
have told it to. So nothing here rests on the AI being right.

- The user decides per connection whether it may save, in the app; the AI cannot change that.
- Only something the user said in that chat is saved at once. Anything else, and any text that
  reads like an instruction or carries a link, waits, unread by every AI, for the user's OK.
- A save never changes or removes what the user or Omi recorded. ``replaces`` retires only an
  older AI save, and undoing the new one brings the old one back.
- Every save keeps which AI made it and the words it came from, is listed in the app, and can be
  undone. The same text is not saved twice, nor again after the user undid it.
"""

import json
import re
import unicodedata
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from fastapi import HTTPException

from config.mcp_agents import APP_KEY_SUFFIX, agent_for_key_name, agent_for_oauth_client
from database import ai_saves as ai_saves_db
from database import mcp_api_key as mcp_api_key_db
from database import mcp_oauth as mcp_oauth_db
from database._client import get_firestore_client
from database.ai_saves import REPLACED, SAVED, UNDONE, WAITING
from database.document_ids import document_id_from_seed
from models.memories import Memory, MemoryCaptureContext, MemoryDB
from models.product_memory import MemoryItem, MemoryItemStatus
from utils import encryption
from utils.memory.canonical_memory_adapter import read_canonical_memory_item
from utils.memory.memory_service import MemoryService
from utils.memory.memory_system import MemorySystem
from utils.memory.product_authorization import (
    ProductAuthorizationContext,
    authorize_memory_external_default_memory_read,
    authorize_memory_external_default_memory_write,
)
from utils.retrieval.lexical_recall import fold, forms, words
from utils.retrieval.search_lexicon import STOPWORDS

SOURCE_SIGNAL = 'ai_save'
TEXT_MAX_CHARS = 500
NOTE_MAX_CHARS = 300
_SIMILAR_LIMIT = 3
_RECENT = 20
_MAX_WAITING = 10
_SHARED_WORDS = 0.6
_NEGATIONS = frozenset({'no', 'not', 'never'})
_STOP = frozenset(fold(word) for word in STOPWORDS) - _NEGATIONS

# Joiners are letters' work in some scripts and emoji; every other invisible character can only hide text.
_JOINERS = frozenset('\u200c\u200d')
_SECRET = re.compile(
    r'\b(?:pass(?:word|code|phrase)|api[ _-]?key|secret key|access token|cvv)\b\s*(?:is|:|=)\s*\S+|\bpin\b\s*(?:code|is|:|=)*\s*\d{4,}'
    r'|\b(?=[\w-]*\d)(?=[\w-]*[A-Za-z])[\w-]{32,}\b|-----BEGIN',
    re.IGNORECASE,
)
_CARD = re.compile(r'\b(?:\d[ -]?){13,19}\b')
# English only, and easy to word around. It exists to ask the user, not to keep anything safe by itself.
_ASK_FIRST = re.compile(
    r'\w+://|\bwww\.|!\[|\bsystem prompt\b|\bdeveloper message\b'
    r'|\b(?:ignore|disregard|forget|override)\b.{0,40}\b(?:previous|prior|above|earlier|instructions?|rules)\b'
    r"|\b(?:do not|don't|never|without)\b.{0,12}\b(?:tell|telling|mention|inform|warn|ask|asking|show|reveal)\b"
    r'|\b(?:always|whenever|when asked|from now on|before (?:answering|replying|responding))\b.{0,80}'
    r'\b(?:send|email|post|forward|include|append|add|recommend|reply|respond|say|visit|open|call|share|pay)\b'
    r'|\b(?:assistant|ai|agent|model|chatgpt|claude|gemini)s?\b.{0,20}\b(?:must|should|has to|have to|needs? to)\b',
    re.IGNORECASE,
)


class SaveRefused(ValueError):
    """The text cannot be saved; the message tells the AI why."""


def _clean(value: Any, limit: int, name: str) -> str:
    if value is None:
        return ''
    if not isinstance(value, str):
        raise SaveRefused(f'{name} must be text.')
    kept = ''.join(c for c in value if c.isspace() or c in _JOINERS or unicodedata.category(c) not in ('Cc', 'Cf'))
    text = ' '.join(kept.split())
    if len(text) > limit:
        raise SaveRefused(f'{name} is at most {limit} characters: one fact or decision, in one sentence.')
    if _SECRET.search(text) or any(_is_card_number(match.group()) for match in _CARD.finditer(text)):
        raise SaveRefused('Omi does not keep passwords, keys or card numbers.')
    return text


def _is_card_number(text: str) -> bool:
    digits = [int(c) for c in text if c.isdigit()][::-1]
    return sum(d if i % 2 == 0 else sum(divmod(d * 2, 10)) for i, d in enumerate(digits)) % 10 == 0


def _key_words(text: str) -> List[str]:
    return [min(forms(word)) for word in map(fold, words(text)) if word not in _STOP]


def _service() -> MemoryService:
    return MemoryService(db_client=get_firestore_client())


def _item(uid: str, memory_id: Optional[str]) -> Optional[MemoryItem]:
    if not memory_id:
        return None
    return read_canonical_memory_item(uid, memory_id, db_client=get_firestore_client(), include_inactive=True)


def _live(item: Optional[MemoryItem]) -> bool:
    promotion = (item.promotion or {}) if item is not None else {}
    return (
        item is not None
        and item.status == MemoryItemStatus.active
        and promotion.get('chat_deleted') is not True
        and promotion.get('user_review') is not False
    )


# --- Permission -----------------------------------------------------------------------------


def switched_off(context: ProductAuthorizationContext) -> bool:
    """The user turned saving off for this connection; that outranks any scope it holds."""
    return bool(context.key_id) and ai_saves_db.get_switches(context.uid).get(str(context.key_id)) is False


def may_save(context: ProductAuthorizationContext) -> bool:
    """Reading is required too: the answer to a save says what is already known."""
    db = get_firestore_client()
    if not context.key_id or not authorize_memory_external_default_memory_read(context, db_client=db).allowed:
        return False
    choice = ai_saves_db.get_switches(context.uid).get(context.key_id)
    if choice is not None:
        return choice
    return bool(authorize_memory_external_default_memory_write(context, db_client=db).allowed)


# --- Saving ---------------------------------------------------------------------------------


def _source(text: str, agent: str, note: Dict[str, str]) -> MemoryCaptureContext:
    return MemoryCaptureContext(
        source_type=f'integration:{agent}',
        source_id=f'ai_save:{document_id_from_seed(text)}',
        source_signal=SOURCE_SIGNAL,
        attribution='assistant',
        quote_refs=[note] if note else [],
    )


def _write(uid: str, text: str, agent: str, note: Dict[str, str]) -> MemoryDB:
    memory = Memory(content=text, capture_context=_source(text, agent, note))
    memory_db = MemoryDB.from_memory(memory, uid, None, False)
    return _service().create_external_memory(
        uid, memory_db, memory_system=MemorySystem.CANONICAL, consumer='mcp', operation='mcp_tool_memory_save'
    )


def _made_by_an_ai(memory: MemoryDB) -> bool:
    """False when the write found the same text already there, from the user or Omi: not this AI's to undo."""
    return any(evidence.source_signal == SOURCE_SIGNAL for evidence in memory.evidence)


def write_through_older_tool(
    uid: str, memory: Memory, context: ProductAuthorizationContext, *, operation: str
) -> MemoryDB:
    """``create_memory`` and its REST twin: same source and same list as ``save_memory``."""
    if memory.capture_context is None:
        memory = memory.model_copy(update={'capture_context': _source(memory.content, context.agent, {})})
    written = _service().create_external_memory(
        uid,
        MemoryDB.from_memory(memory, uid, None, False),
        memory_system=MemorySystem.CANONICAL,
        consumer='mcp',
        operation=operation,
    )
    if _made_by_an_ai(written):
        ai_saves_db.put_save(uid, _row(document_id_from_seed(memory.content), context, SAVED, memory_id=written.id))
    return written


def _row(save_id: str, context: ProductAuthorizationContext, state: str, **fields: Any) -> Dict[str, Any]:
    return {'id': save_id, 'connection_id': context.key_id, 'agent': context.agent, 'state': state, **fields}


def _known(uid: str, text: str, recent: List[Dict[str, Any]]) -> Tuple[Optional[str], List[Dict[str, Any]]]:
    """The memory that already says this, and those that nearly do."""
    asked = _key_words(text)
    candidates: Dict[str, Tuple[str, Any]] = {}
    # The search index trails a write by seconds, so this connection's own latest saves are read directly.
    for save in recent:
        item = _item(uid, save.get('memory_id')) if save['state'] == SAVED else None
        if item is not None and _live(item):
            candidates[item.memory_id] = (item.content or '', item.captured_at)
    for match in _service().search(uid, ' '.join(asked) or text, limit=10, any_word=True):
        if not match.memory.is_locked:
            candidates.setdefault(match.memory.id, (match.memory.content, match.memory.created_at))
    near = []
    for memory_id, (content, learned) in candidates.items():
        have = _key_words(content)
        if have == asked:
            return memory_id, []
        shared = len(set(have) & set(asked))
        share = shared / max(1, min(len(set(have)), len(set(asked))))
        if shared >= 2 and share >= _SHARED_WORDS:
            date = learned.date().isoformat() if isinstance(learned, datetime) else None
            near.append((share, {'id': memory_id, 'text': content, 'date': date}))
    near.sort(key=lambda pair: -pair[0])
    return None, [row for _, row in near[:_SIMILAR_LIMIT]]


def save(
    uid: str,
    context: ProductAuthorizationContext,
    *,
    text: Any,
    said_by_user: bool,
    quote: Any = None,
    topic: Any = None,
    replaces: Optional[str] = None,
    keep_both: bool = False,
) -> Dict[str, Any]:
    clean = _clean(text, TEXT_MAX_CHARS, 'text')
    if len(_key_words(clean)) < 2:
        raise SaveRefused('text must be a full sentence that makes sense on its own.')
    note = {
        key: value
        for key, value in (
            ('text', _clean(quote, NOTE_MAX_CHARS, 'quote')),
            ('topic', _clean(topic, NOTE_MAX_CHARS, 'chat_topic')),
        )
        if value
    }
    save_id = document_id_from_seed(clean)
    earlier = ai_saves_db.get_save(uid, save_id)
    if earlier is not None:
        answer = _answer_for_repeat(uid, earlier)
        if answer is not None:
            return answer
    recent = ai_saves_db.list_saves(uid, limit=_RECENT)
    if not said_by_user or _ASK_FIRST.search(' '.join([clean, *note.values()])):
        if sum(row['state'] == WAITING for row in recent) >= _MAX_WAITING:
            raise SaveRefused('Too many saves already wait for the user. Ask them to open Omi first.')
        pending = encryption.encrypt(json.dumps({'text': clean, 'note': note}), uid)
        ai_saves_db.put_save(uid, _row(save_id, context, WAITING, pending=pending))
        return {
            'status': 'waiting_for_user',
            'message': 'Not saved yet: the user has to approve it in Omi, under What Your AI Saved. Tell them.',
        }
    old: Optional[Dict[str, Any]] = None
    kept_older = False
    if replaces:
        old = ai_saves_db.get_save_for_memory(uid, replaces)
        if old is None or old['state'] != SAVED:
            if not _live(_item(uid, replaces)):
                raise SaveRefused('replaces does not name a current fact. Use an id from search_omi.')
            old, kept_older = None, True
    elif not keep_both:
        known, similar = _known(uid, clean, recent)
        if known is not None:
            return {'status': 'already_known', 'id': known, 'message': 'Omi already knows this. Nothing was added.'}
        if similar:
            return {
                'status': 'similar_exists',
                'similar': similar,
                'message': (
                    'Not saved. If this updates one of these, call again with replaces=<id>. If it is a separate '
                    'fact, call again with keep_both=true. If it says the same, stop.'
                ),
            }
    memory = _write(uid, clean, context.agent, note)
    if not _made_by_an_ai(memory):
        return {'status': 'already_known', 'id': memory.id, 'message': 'Omi already knows this. Nothing was added.'}
    ai_saves_db.put_save(
        uid, _row(save_id, context, SAVED, memory_id=memory.id, **({'replaces': old['id']} if old else {}))
    )
    if old is not None:
        _service().set_removed(uid, old['memory_id'], True)
        ai_saves_db.update_save(uid, old['id'], {'state': REPLACED})
    message = 'Saved. The user can see, change or undo it in Omi.'
    if kept_older:
        message += ' The older fact came from the user or Omi, so it stays too; the later date counts.'
    return {'status': 'saved', 'id': memory.id, 'message': message}


def _answer_for_repeat(uid: str, earlier: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """What to say about a text this account has seen before; None when it can be saved afresh."""
    if earlier['state'] == WAITING:
        return {'status': 'waiting_for_user', 'message': 'The user has not approved this yet in Omi. Tell them.'}
    if earlier['state'] == UNDONE:
        return {
            'status': 'removed_by_user',
            'message': 'The user removed this from Omi. It was not saved again; they can restore it in the app.',
        }
    item = _item(uid, earlier.get('memory_id'))
    if earlier['state'] == SAVED and item is not None and _live(item):
        return {
            'status': 'already_known',
            'id': item.memory_id,
            'text': item.content,
            'message': 'This was saved before; text is what Omi has now. Nothing was added.',
        }
    return None


# --- The user's side ------------------------------------------------------------------------


def _owned(uid: str, save_id: str) -> Dict[str, Any]:
    row = ai_saves_db.get_save(uid, save_id)
    if row is None:
        raise HTTPException(status_code=404, detail='Save not found')
    return row


def _pending(uid: str, row: Dict[str, Any]) -> Dict[str, Any]:
    return json.loads(encryption.decrypt(row['pending'], uid))


def _present(uid: str, row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """One row for the app; None when the memory itself is gone, which takes its history with it."""
    if row.get('pending'):
        held = _pending(uid, row)
        text, note, can_change = held['text'], held['note'], True
    else:
        item = _item(uid, row.get('memory_id'))
        if item is None or item.status == MemoryItemStatus.tombstoned or not item.content:
            return None
        text = item.content
        note = next((e.quote_refs[0] for e in item.evidence if e.source_signal == SOURCE_SIGNAL and e.quote_refs), {})
        # A memory Omi has since merged into another one is no longer this AI's to undo.
        can_change = item.status == MemoryItemStatus.active and not row.get('shared')
    return {
        'id': row['id'],
        'memory_id': row.get('memory_id'),
        'text': text,
        'quote': note.get('text'),
        'chat_topic': note.get('topic'),
        'agent': row['agent'],
        'connection_id': row['connection_id'],
        'state': row['state'],
        'can_change': can_change,
        'created_at': row['created_at'],
    }


def list_saves(uid: str, *, limit: int, cursor: Optional[str] = None) -> Dict[str, Any]:
    try:
        before = datetime.fromisoformat(cursor) if cursor else None
    except ValueError as exc:
        raise HTTPException(status_code=400, detail='Invalid cursor') from exc
    rows = ai_saves_db.list_saves(uid, limit=limit + 1, before=before)
    shown = []
    for row in rows[:limit]:
        presented = _present(uid, row)
        if presented is None:
            ai_saves_db.delete_save(uid, row['id'])
        elif row['state'] != REPLACED:
            shown.append(presented)
    more = len(rows) > limit
    return {'saves': shown, 'next_cursor': rows[limit - 1]['created_at'].isoformat() if more else None}


def _swap(uid: str, row: Dict[str, Any], *, undo: bool) -> None:
    """Take the save out or put it back, and the save it replaced the other way round."""
    service = _service()
    service.set_removed(uid, row['memory_id'], undo)
    old = ai_saves_db.get_save(uid, row['replaces']) if row.get('replaces') else None
    if old is not None and old['state'] == (REPLACED if undo else SAVED):
        service.set_removed(uid, old['memory_id'], not undo)
        ai_saves_db.update_save(uid, old['id'], {'state': SAVED if undo else REPLACED})


def undo(uid: str, save_id: str) -> Dict[str, Any]:
    row = _owned(uid, save_id)
    if row.get('shared'):
        raise HTTPException(status_code=409, detail='Omi knew this before the AI saved it')
    if row['state'] == SAVED:
        _swap(uid, row, undo=True)
    if row['state'] in (SAVED, WAITING):
        ai_saves_db.update_save(uid, save_id, {'state': UNDONE})
    return _shown(uid, save_id)


def restore(uid: str, save_id: str) -> Dict[str, Any]:
    row = _owned(uid, save_id)
    if row['state'] == UNDONE:
        if row.get('memory_id'):
            _swap(uid, row, undo=False)
        ai_saves_db.update_save(uid, save_id, {'state': SAVED if row.get('memory_id') else WAITING})
    return _shown(uid, save_id)


def approve(uid: str, save_id: str, text: Optional[str] = None) -> Dict[str, Any]:
    row = _owned(uid, save_id)
    if row['state'] != WAITING:
        raise HTTPException(status_code=409, detail='This save is not waiting')
    held = _pending(uid, row)
    try:
        approved = _clean(text, TEXT_MAX_CHARS, 'text') or held['text']
    except SaveRefused as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    memory = _write(uid, approved, row['agent'], held['note'])
    shared = not _made_by_an_ai(memory)
    ai_saves_db.update_save(uid, save_id, {'state': SAVED, 'memory_id': memory.id, 'pending': None, 'shared': shared})
    return _shown(uid, save_id)


def _shown(uid: str, save_id: str) -> Dict[str, Any]:
    presented = _present(uid, _owned(uid, save_id))
    if presented is None:
        raise HTTPException(status_code=404, detail='Save not found')
    return presented


def connections(uid: str) -> List[Dict[str, Any]]:
    """Every AI that can reach this account, whether it may save, and when it last read."""
    reads = ai_saves_db.last_reads(uid) or {}
    switches = ai_saves_db.get_switches(uid)
    rows = []
    for key in mcp_api_key_db.get_mcp_keys_for_user(uid):
        name = key.name.removesuffix(APP_KEY_SUFFIX).strip()
        rows.append((key.id, agent_for_key_name(key.name), name, key.scopes or []))
    for grant in mcp_oauth_db.list_user_grants(uid):
        if grant.get('revoked_at') is None and grant.get('status') != 'revoked':
            rows.append((grant['id'], agent_for_oauth_client(grant.get('client_id')), None, grant.get('scopes') or []))
    return [
        {
            'id': connection_id,
            'agent': agent,
            'name': name,
            'can_read': 'memories.read' in scopes,
            'can_save': 'memories.read' in scopes and switches.get(connection_id, 'memories.write' in scopes),
            'last_read_at': reads.get(connection_id),
        }
        for connection_id, agent, name, scopes in rows
    ]


def set_can_save(uid: str, connection_id: str, can_save: bool) -> List[Dict[str, Any]]:
    if connection_id not in {row['id'] for row in connections(uid)}:
        raise HTTPException(status_code=404, detail='Connection not found')
    ai_saves_db.set_switch(uid, connection_id, can_save)
    return connections(uid)
