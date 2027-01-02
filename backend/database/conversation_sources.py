"""Check explicit conversation references on bounded pages of derived records."""

import json
import logging
from importlib import import_module
import re
from collections.abc import Mapping
from contextlib import contextmanager
from typing import TypeGuard, TypeVar

from google.api_core.exceptions import DeadlineExceeded, GoogleAPICallError, RetryError

from database import _client, memory_source_diagnostics as diagnostics, rpc_deadline
from database.conversation_markers import BATCH_READ_SECONDS, ConversationMarkersUnavailable, deleted_ids
from database.firestore_retry import FIRESTORE_NO_RETRY
from utils.observability.fallback import record_fallback
from utils.other.list_budget import ListReadBudget, ListReadBudgetExhausted, budgeted_get_all
from models.pre_pairing_quarantine import is_pre_pairing_quarantined

T = TypeVar('T')
logger = logging.getLogger(__name__)

# A stored tool call keeps its input and output as text that can be cut anywhere, so it cannot be parsed.
_UUID = r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}'
_TOOL_IDS = re.compile(rf'(source|conversation)_?ids?[\\"\s:\[]+([^\\"/\s,\]}}]+)|\b({_UUID})\b', re.I)


def _field(row, name):
    return row.get(name) if isinstance(row, Mapping) else getattr(row, name, None)


def _evidence_sources(row):
    yield _field(row, 'conversation_id')
    if _field(row, 'source_type') == 'conversation':
        yield _field(row, 'source_id')


def _citation(block):
    if _field(block, 'type') == 'citation' and _field(block, 'kind') == 'conversation':
        key = _field(block, 'sourceId')
        return key if isinstance(key, str) else None
    return None


def _block_source(block):
    if _field(block, 'type') == 'itemLink' and _field(block, 'kind') == 'conversation':
        return _field(block, 'id')
    if _field(block, 'type') in ('captureLink', 'conversationLink'):
        return _field(block, 'conversation_id')
    return None


def _metadata(row):
    metadata = _field(row, 'metadata')
    if isinstance(metadata, str) and metadata.lstrip().startswith('{'):
        try:
            metadata = json.loads(metadata)
        except ValueError:
            return {}
    return metadata if isinstance(metadata, Mapping) else {}


def _block_containers(row):
    if not isinstance(row, Mapping):
        return
    if isinstance(row.get('content_blocks'), list):
        yield row
    metadata = _metadata(row)
    if isinstance(metadata.get('content_blocks'), list):
        yield metadata


def _preview_sources(item):
    # Mac links and resources and Windows evidence use different ID spellings.
    yield _field(item, 'conversationId')
    yield _citation(item)
    if _field(item, 'referenceKind') == 'conversation':
        yield _field(item, 'sourceID')


def _cached_sources(row):
    for container in _block_containers(row):
        for block in container['content_blocks']:
            yield from _preview_sources(block)
    metadata = _metadata(row)
    for entries in (metadata.get('resources'), _field(metadata.get('evidence'), 'references')):
        for entry in entries if isinstance(entries, list) else ():
            yield from _preview_sources(entry)


def _public_sources(row):
    yield from _cached_sources(row)
    for container in _block_containers(row):
        for block in container['content_blocks']:
            if _field(_field(block, 'subject'), 'kind') == 'capture':
                yield _field(_field(block, 'subject'), 'id')
            # An answer that edited a conversation stores no memories_id either, only this receipt.
            if _field(block, 'targetKind') == 'conversation':
                yield _field(block, 'targetId')


def _strip_previews(msg, stale):
    def keep(item):
        return not any(isinstance(key, str) and key in stale for key in (_block_source(item), *_preview_sources(item)))

    if isinstance(msg.get('content_blocks'), list):
        msg['content_blocks'] = [block for block in msg['content_blocks'] if keep(block)]
    metadata = _metadata(msg)
    updated = dict(metadata)
    for field in ('content_blocks', 'resources'):
        if isinstance(entries := metadata.get(field), list):
            updated[field] = [item for item in entries if keep(item)]
    evidence = metadata.get('evidence')
    if isinstance(evidence, Mapping) and isinstance(refs := evidence.get('references'), list):
        updated['evidence'] = {**evidence, 'references': [ref for ref in refs if keep(ref)]}
    if updated != metadata:
        msg['metadata'] = json.dumps(updated) if isinstance(msg['metadata'], str) else updated


def names_a_document(key: str) -> bool:
    """Firestore refuses to look up any other id, so it names no conversation."""
    refused = re.fullmatch(r'\.\.?|__.*__|.*[/\ud800-\udfff].*', key, re.S)
    return not refused and 0 < len(key.encode()) <= 1500


def deletions_carried_out(uid: str, ids: set[str], *, client=None) -> set[str]:
    """The ids whose owner deleted the conversation for good.

    An id without a record is not one of them, nor is a record that a merge wrote (its words live on in
    another conversation) or that still waits on a legal hold.
    """
    if not uid or not names_a_document(uid):
        raise ConversationMarkersUnavailable("Invalid owner")
    keys = sorted(filter(names_a_document, ids))
    deleted: set[str] = set()
    if not keys:
        return deleted
    try:
        if client is None:
            from database._client import get_firestore_client

            client = get_firestore_client()
        user = client.collection('users').document(uid)
        for start in range(0, len(keys), 100):
            markers = client.get_all(
                [user.collection('deleted_conversations').document(key) for key in keys[start : start + 100]],
                field_paths=['sync_merged_into', 'kept_by_merge', 'legal_hold_deferred'],
                timeout=BATCH_READ_SECONDS,
                retry=FIRESTORE_NO_RETRY,
            )
            candidates = []
            for doc in markers:
                if not doc.exists:
                    continue
                marker = doc.to_dict() or {}
                if any(marker.get(key) for key in ('sync_merged_into', 'kept_by_merge', 'legal_hold_deferred')):
                    continue
                candidates.append(user.collection('conversations').document(doc.id))
            # A marker alone proves intent. Until the raw row is gone or retired it still backs shared rows.
            if candidates:
                for row in client.get_all(
                    candidates,
                    field_paths=['deleted', 'sync_merged_into'],
                    timeout=BATCH_READ_SECONDS,
                    retry=FIRESTORE_NO_RETRY,
                ):
                    data = row.to_dict() or {}
                    if not row.exists or (data.get('deleted') is True and not data.get('sync_merged_into')):
                        deleted.add(row.id)
    except Exception as exc:
        raise ConversationMarkersUnavailable('Conversation visibility unavailable') from exc
    return deleted


def _tool_call_ids(row, *, explicit_only=False):
    """Ids a Mac tool call mentions. Some belong to a memory or a task."""
    for container in _block_containers(row):
        for block in container['content_blocks']:
            if _field(block, 'type') == 'toolCall':
                for text in (_field(block, 'inputDetails'), _field(block, 'output')):
                    if isinstance(text, str):
                        # SQL column names and graph source IDs are not explicit conversation links.
                        for kind, named, bare in _TOOL_IDS.findall(text):
                            found = re.search(_UUID, named or '', re.I)
                            key = found[0] if found else named or bare
                            if not explicit_only or (kind.lower() == 'conversation' and found):
                                yield key


def memory_conversation_ids(row):
    memory = getattr(row, 'memory', row)
    for container in _block_containers(memory):
        for block in container['content_blocks']:
            yield _block_source(block)
    for linked_memory in _field(memory, 'memories') or ():
        yield _field(linked_memory, 'id')
    # Legacy chat uses memories_id for references to conversation documents.
    linked = _field(memory, 'memories_id')
    if isinstance(linked, (list, tuple)):
        yield from linked
    for source in _field(memory, 'provenance') or ():
        if _field(source, 'kind') == 'conversation':
            yield _field(source, 'id')
    for item in (memory, _field(memory, 'candidate')):
        if item is None:
            continue
        yield _field(item, 'source_conversation_id')
        yield from _evidence_sources(item)
        for key in ('evidence', 'evidence_set'):
            entries = _field(item, key) or ()
            if isinstance(entries, Mapping):
                yield from _evidence_sources(entries)
                entries = entries.get('references') or ()
            for evidence in entries:
                yield from _evidence_sources(evidence)


def _summary_sources(row):
    for field in (
        'conversation_refs',
        'highlights',
        'action_items',
        'unresolved_questions',
        'decisions_made',
        'knowledge_nuggets',
        'locations',
    ):
        for item in row.get(field) or ():
            if not isinstance(item, Mapping):
                continue
            if field == 'conversation_refs':
                yield item.get('id')
            elif field == 'highlights':
                values = item.get('conversation_ids')
                if isinstance(values, list):
                    yield from values
            elif field == 'action_items':
                yield item.get('source_conversation_id')
            else:
                yield item.get('conversation_id')


def sources_to_check(uid, ids, *, client=None, budget=None):
    """Narrow a released memory, task or recap page before checking its sources."""
    from database.generation_sources import sparse_sources

    # Check a single Firestore membership window directly. Larger lists of
    # released derivatives rely on the generation invariant: in the
    # absence of markers or withdrawals their original source links remain
    # valid. This does not establish structural integrity of each recording.
    # Card pages always verify their own reciprocal claims.
    if len(ids) > 30 and uid and all(names_a_document(key) for key in ids):
        try:
            affected = sparse_sources(uid, client=client, budget=budget)
        except ListReadBudgetExhausted as exc:
            raise ConversationMarkersUnavailable('Referenced conversations unavailable') from exc
        if affected is not None:
            return ids & affected
    return ids


def visible_records(uid: str, rows: list[T], *, client, budget=None, summaries: bool = False) -> list[T]:
    """Keep unlinked rows and suppress any record linked to a withheld source."""
    sources = _summary_sources if summaries else memory_conversation_ids
    refs = [{cid for cid in sources(row) if isinstance(cid, str) and cid} for row in rows]
    ids = set().union(*refs)
    if not ids:
        return rows
    with diagnostics.observe(budget):
        # Only apply the generation invariant to the owner recap list. Detail
        # and external summary reads still check every linked card.
        recap_page = summaries and isinstance(budget, ListReadBudget) and budget.route == 'daily_summaries'
        if not summaries or recap_page:
            ids = sources_to_check(uid, ids, client=client, budget=budget)
        if not ids:
            return rows
        removed = deleted_ids(uid, ids, client=client, budget=budget, compact=len(ids) >= 10)
        remaining = ids & set().union(*(group for group in refs if removed.isdisjoint(group)))
        try:
            removed = removed | withheld_sources(uid, remaining, client=client, budget=budget)
        except ConversationMarkersUnavailable as exc:
            if recap_page and exc.operation == 'source_batch_get':
                # Batch errors can contain document paths. Report only the underlying error class.
                logger.warning('recap recording batch unavailable cause=%s', type(exc.__cause__).__name__)
            raise
    return [row for row, linked in zip(rows, refs) if linked.isdisjoint(removed)]


def _owner_list(budget: object) -> TypeGuard[ListReadBudget]:
    return isinstance(budget, ListReadBudget) and budget.route in {
        'action-items',
        'action-item-ids',
        'memories',
        'daily_summaries',
    }


@contextmanager
def _source_budget(budget):
    """Include multipart and lake reads in the list deadline, including evidence behind a redirect."""
    if not _owner_list(budget):
        yield
        return
    transcript_multipart = import_module('database.transcript_multipart')
    deadline = transcript_multipart.ReadDeadline.start(budget.rpc_timeout())
    with (
        rpc_deadline.rpc_deadline(deadline.expires_at),
        transcript_multipart.use_read_deadline(deadline),
        transcript_multipart.use_document_budget(budget),
    ):
        yield


def _list_sources(client, references, budget, ids: set[str]):
    """Read only disclosure inputs. Retry one slow or incomplete batch under the original deadline."""
    disclosure = import_module('utils.conversations.media_disclosure')
    fields = [
        *disclosure.LIVE_SOURCE_FIELDS,
        'transcript_segments',
        'transcript_segments_compressed',
        '_recovery_transcript_decoded',
        'recorded_start',
        'server_batch_only',
        'server_batch_audio_start',
        'external_data.merge_metadata',
        'merge_target_job_id',
        'structured',
        'apps_results',
    ]
    return _source_batch(client, references, budget, ids, fields)


def _source_batch(client, references, budget, ids, fields):
    for attempt in range(2):
        if budget.available_scan_rows is not None and budget.available_scan_rows < len(references):
            raise ListReadBudgetExhausted('scan_cap')
        if len(references) > budget.remaining_documents:
            budget.mark_exhausted('documents')
            raise ListReadBudgetExhausted('documents')
        try:
            # A larger ID census read may be too heavy for one RPC. Retry
            # each document only once, in the original 50-source groups.
            size = 50 if attempt else 100
            docs = []
            for start in range(0, len(references), size):
                batch = references[start : start + size]
                timeout = min(BATCH_READ_SECONDS, budget.rpc_timeout())
                budget.charge(len(batch))
                docs.extend(client.get_all(batch, field_paths=fields, retry=FIRESTORE_NO_RETRY, timeout=timeout))
                if len(docs) != start + len(batch):
                    break
        except (DeadlineExceeded, TimeoutError):
            if attempt:
                diagnostics.note('timeout', next(iter(ids)) if len(ids) == 1 else None)
                raise
            continue
        if len(docs) == len(references):
            return docs
        if attempt:
            diagnostics.note('short_read', min(set(ids) - {doc.id for doc in docs}, default=None))
    raise ConversationMarkersUnavailable('Incomplete conversation batch')


def _recap_checks(uid, keys, client, budget):
    """Resolve marker-heavy pages from live card metadata before loading speech.

    A marker can belong to a recording or a neighbouring claimant. The owner
    card reader checks both, including reciprocal claims and nearby sync cuts.
    Only an unchanged card clears the check without its transcript.
    """
    disclosure = import_module('utils.conversations.media_disclosure')
    coll = client.collection('users').document(uid).collection('conversations')
    fields = [
        *disclosure.LIVE_SOURCE_FIELDS,
        'has_sync_speech_revision',
        '_recovery_transcript_decoded',
        'external_data.merge_metadata',
    ]
    pending = set(keys)
    rows = []
    for start in range(0, len(keys), 50):
        batch = keys[start : start + 50]
        docs = _source_batch(client, [coll.document(key) for key in batch], budget, set(batch), fields)
        if {doc.id for doc in docs} != set(batch) or any(type(doc.exists) is not bool for doc in docs):
            raise ConversationMarkersUnavailable('Incomplete conversation batch')
        for doc in docs:
            if not doc.exists:
                pending.remove(doc.id)
                continue
            row = doc.to_dict() or {}
            # Leave aliases, redirects, incomplete clocks and recovery failures
            # to the existing reader, which also handles legacy inline data.
            if (
                row.get('id') == doc.id
                and row.get('owner_uid', uid) == uid
                and row.get('started_at')
                and row.get('finished_at')
                and not row.get('is_locked')
                and not row.get('sync_merged_into')
                and not row.get('v3_claims_transferred_to')
                and row.get('_recovery_transcript_decoded') is not False
            ):
                rows.append(row)
    # Defer any requested reload to _chat_views so it uses the full derivative
    # checks, the same deadline and the usual incomplete-batch handling.
    clear = disclosure.visible_cards(
        uid,
        rows,
        owner=True,
        allow_claimed_sources=True,
        for_search=True,
        require_sources=True,
        firestore_client=client,
        budget=budget,
        checked_markers={row['id']: False for row in rows},
        load=lambda _: [],
        unreadable=set(),
    )
    pending.difference_update(row['id'] for row in clear)
    budget.check()
    return sorted(pending)


def _log_id_failure(budget, count, phase, reason):
    if _owner_list(budget) and budget.route == 'action-item-ids':
        logger.warning(
            'action item ID verification failed phase=%s sources=%d documents=%d elapsed=%.2f reason=%s',
            phase,
            count,
            budget.docs_scanned,
            budget.elapsed_seconds,
            budget.exhaustion_reason or reason,
        )


def withheld_sources(uid, ids, *, client=None, budget=None, locked=None):
    """Check marker-cleared references before serving an unbounded quote or derivative.

    A released record can outlive its source. Only an explicit absent snapshot
    preserves this legacy case. An incomplete batch cannot authorize it.
    """
    if not ids:
        return set()
    from database.transcript_pointer import TranscriptPointerError

    if budget is not None and (budget.exhaustion_reason or not budget.remaining_documents):
        # A marker read can spend the last document before we verify the source itself.
        if _owner_list(budget) and budget.route != 'action-items':
            diagnostics.note('budget_exhausted')
            _log_id_failure(budget, len(ids), 'markers', 'documents')
            raise ConversationMarkersUnavailable('Referenced conversations unavailable')
        budget.mark_partial()
        return set(ids)
    client = client if client is not None else _client.get_firestore_client()
    keys = sorted(ids)
    withheld = set()
    batch_size = 50 if _owner_list(budget) else 250

    try:
        with _source_budget(budget):
            if _owner_list(budget) and budget.route == 'daily_summaries' and len(keys) > 30:
                keys = _recap_checks(uid, keys, client, budget)
            if _owner_list(budget) and budget.route == 'action-item-ids':
                # Metadata cannot prove a transcript decodes or its object exists.
                # Amortize the RPC cost without skipping the full derivative check.
                batch_size = 100
            for start in range(0, len(keys), batch_size):
                batch = set(keys[start : start + batch_size])
                absent = set()
                views, reduced = _chat_views(uid, batch, client, budget, absent=absent, derivatives=True, locked=locked)
                if _owner_list(budget):
                    budget.check()
                withheld.update(batch - absent - (views.keys() - reduced))
    except (
        ConversationMarkersUnavailable,
        GoogleAPICallError,
        RetryError,
        TimeoutError,
        ListReadBudgetExhausted,
        TranscriptPointerError,
    ) as exc:
        _log_id_failure(budget, len(ids), 'transcripts', type(exc.__cause__ or exc).__name__)
        if isinstance(exc, ConversationMarkersUnavailable):
            raise
        raise ConversationMarkersUnavailable('Referenced conversations unavailable') from exc
    return withheld


def removed_text_risk(uid: str, ids: set[str]) -> str | None:
    """Whether text its owner blanked can survive in records made from these conversations.

    Editing a line leaves the summary, memories, tasks and recap made from it unchanged. The flag only
    narrows the read; the corrected text decides.
    """
    from database import conversations

    if not all(names_a_document(key) for key in ids):
        return 'unknown_source'
    rows = conversations.db.collection('users').document(uid).collection('conversations')
    docs = conversations.db.get_all(
        [rows.document(key) for key in ids],
        field_paths=['has_user_transcript_corrections'],
        timeout=BATCH_READ_SECONDS,
        retry=FIRESTORE_NO_RETRY,
    )
    found = {doc.id: doc.to_dict() or {} for doc in docs if doc.exists}
    if found.keys() != ids:
        return 'unknown_source'
    corrected = {key for key, row in found.items() if row.get('has_user_transcript_corrections')}
    if not corrected:
        return None
    read = conversations.get_conversations_by_id_without_photos(uid, sorted(corrected), include_discarded=True)
    if {row['id'] for row in read if row.get('transcript_segments')} != corrected:
        return 'unknown_source'
    blanked = any(not (line.get('text') or '').strip() for row in read for line in row['transcript_segments'])
    return 'blanked_line' if blanked else None


class SourceRemoved(LookupError):
    """A message refers to a conversation its owner has deleted."""


def _source_removed(uid: str, named: set[str], mentioned: set[str], *, client) -> bool:
    """Whether a conversation behind a public answer is gone, by its own marker or through a merge.

    A merge removes a source or points it at the merged conversation, and marks neither. An id a tool
    call only mentions may not be a conversation, so its missing row proves nothing.
    """
    conversations = client.collection('users').document(uid).collection('conversations')
    required, ids, seen = set(named), named | mentioned, set()
    while ids:
        if deleted_ids(uid, ids, client=client):
            return True
        seen |= ids
        merged_into = set()
        refs = [conversations.document(key) for key in ids]
        rows = client.get_all(
            refs,
            timeout=BATCH_READ_SECONDS,
            retry=FIRESTORE_NO_RETRY,
        )
        snapshots = []
        for doc in rows:
            row = (doc.to_dict() if doc.exists else None) or {}
            if row.get('sync_merged_into'):
                merged_into.add(row['sync_merged_into'])
            elif row.get('deleted') or is_pre_pairing_quarantined(row) or (not doc.exists and doc.id in required):
                return True
            elif doc.exists:
                snapshots.append(doc)
        if snapshots:
            views, reduced = _project_snapshots(uid, _snapshot_rows(snapshots), client, None, public=True)
            if reduced or len(views) != len(snapshots):
                return True
        required |= merged_into
        ids = merged_into - seen
    return False


def _snapshot_rows(docs):
    # Materialize each revision once. Firestore's to_dict() deep-copies every transcript.
    conversations = import_module('database.conversations')
    for doc in docs:
        yield doc, (conversations.document_data_with_revision(doc) or {}) if doc.exists else {}


def _chat_views(
    uid, ids, client, budget, *, absent=None, owner_history=False, derivatives=False, locked=None, seen=frozenset()
):
    if not ids:
        return {}, set()
    refs = client.collection('users').document(uid).collection('conversations')
    references = [refs.document(key) for key in ids]
    if derivatives and _owner_list(budget):
        docs = _list_sources(client, references, budget, ids)
    elif budget:
        docs = budgeted_get_all(client, references, budget)
    else:
        docs = client.get_all(references, retry=FIRESTORE_NO_RETRY, timeout=BATCH_READ_SECONDS)
    if derivatives:
        docs = list(docs)
        if (
            len(docs) != len(ids)
            or {doc.id for doc in docs} != set(ids)
            or any(type(doc.exists) is not bool for doc in docs)
        ):
            diagnostics.note(
                'short_read', min(set(ids) - {doc.id for doc in docs if type(doc.exists) is bool}, default=None)
            )
            raise ConversationMarkersUnavailable('Incomplete conversation batch')
    if not derivatives:
        return _project_snapshots(uid, _snapshot_rows(docs), client, budget, absent=absent, owner_history=owner_history)
    # A sync redirect retains its own deleted flag. Verify both ends, including
    # each hop's marker. A missing target cannot stand in for a released row.
    from database.conversation_disclosure import withdrawn

    redirects = {}
    locked_donors = set()
    direct = []
    for doc, row in _snapshot_rows(docs):
        target = row.get('sync_merged_into')
        if not target:
            direct.append((doc, row))
        elif (
            isinstance(target, str)
            and names_a_document(target)
            and target not in seen
            and row.get('owner_uid', uid) == uid
            and row.get('id', doc.id) == doc.id
            and not (
                withdrawn(row)
                or is_pre_pairing_quarantined(row)
                or row.get('deleted_spans')
                or row.get('send_blocked_spans')
                or (row.get('is_locked') and locked is None)
                or row.get('v3_claims_transferred_to')
            )
        ):
            redirects[doc.id] = target
            if row.get('is_locked'):
                locked_donors.add(doc.id)
    views, reduced = _project_snapshots(uid, direct, client, budget, absent=absent, derivatives=True, locked=locked)
    if redirects and len(seen) < 16:
        targets = set(redirects.values())
        targets -= deleted_ids(uid, targets, client=client, budget=budget)
        target_locks = set() if locked is not None else None
        survivors, partial = _chat_views(
            uid, targets, client, budget, derivatives=True, locked=target_locks, seen=seen | frozenset(redirects)
        )
        for donor, target in redirects.items():
            if target in survivors and target not in partial:
                views[donor] = survivors[target]
                if locked is not None and (donor in locked_donors or (target_locks and target in target_locks)):
                    locked.add(donor)
    return views, reduced


def _project_snapshots(
    uid, docs, client, budget, *, absent=None, owner_history=False, public=False, derivatives=False, locked=None
):
    search_disclosure = import_module('utils.conversations.search_disclosure')
    rows = []
    placeholders = {}
    anchors = {}
    aliases = {}
    unreadable: set[str] = set()
    for doc, raw in docs:
        if derivatives and _owner_list(budget):
            budget.check()
        if not doc.exists:
            if absent is not None:
                absent.add(doc.id)
            continue
        if not raw:
            continue
        if derivatives and raw.get('is_locked') and locked is not None:
            locked.add(doc.id)
            raw['is_locked'] = False
        if raw.get('is_locked') or (not derivatives and raw.get('recording')):
            if owner_history and search_disclosure.media_disclosure.is_visible(
                uid, doc.id, raw, marked=False, anchors=anchors
            ):
                placeholders[doc.id] = dict(
                    id=doc.id,
                    is_locked=bool(raw.get('is_locked')),
                    recording=bool(raw.get('recording')),
                    created_at=raw.get('created_at'),
                    structured={'title': '', 'emoji': '', 'overview': ''},
                    transcript_segments=[],
                )
            continue
        if derivatives:
            if raw.get('sync_merged_into') or raw.get('v3_claims_transferred_to') or raw.get('owner_uid', uid) != uid:
                continue
            # On a plain page cards() uses single(), which raises before reporting the affected ID.
            if _owner_list(budget) and raw.get('_recovery_transcript_decoded') is False:
                diagnostics.note('undecodable_transcript', doc.id)
                unreadable.add(doc.id)
                continue
            stored = raw.get('id')
            if stored and stored != doc.id:
                if not isinstance(stored, str) or not names_a_document(stored):
                    continue
                aliases[doc.id] = stored
            try:
                raw['transcript_segments'] = search_disclosure.conversations.decode_transcript_segments_verified(
                    uid, raw.get('transcript_segments', []), bool(raw.get('transcript_segments_compressed'))
                )
            except (ValueError, TypeError):
                # A malformed inline value is already withheld without failing the page.
                continue
            except Exception as error:
                diagnostics.note_read(error, doc.id)
                raise
            raw['id'] = doc.id
            rows.append(raw)
            continue
        raw['id'] = doc.id
        row = search_disclosure.conversations.prepare_conversation_for_read(
            raw, uid, firestore_client=client, read_budget=budget
        )
        if row:
            rows.append(row)
    if aliases:
        removed = deleted_ids(uid, aliases.values(), client=client, budget=budget)
        rows = [row for row in rows if aliases.get(row['id']) not in removed]
    if public:
        projected = search_disclosure.media_disclosure.visible_cards(
            uid, rows, owner=False, for_search=True, firestore_client=client, unreadable=set()
        )
    else:
        # A message page can survive even when none of its linked cards can be verified.
        projected = search_disclosure.cards(
            uid,
            rows,
            budget=budget,
            firestore_client=client,
            unreadable=unreadable,
            allow_all_unreadable=True,
            require_sources=derivatives,
        )
        if derivatives and unreadable:
            # Released clients replace cached memories and recaps on 200. Missing IDs delete tasks.
            if not _owner_list(budget):
                raise ConversationMarkersUnavailable('Conversation sources unavailable')
            if budget.route != 'action-items':
                logger.warning('conversation source verification reason=unreadable count=%d', len(unreadable))
                raise ConversationMarkersUnavailable('Conversation sources unavailable')
            budget.mark_partial()
            record_fallback(
                component='firestore_read',
                from_mode='source_verification',
                to_mode='verified_subset',
                reason='unavailable',
                outcome='degraded',
            )
            projected = [row for row in projected if row['id'] not in unreadable]
    views = {row['id']: row for row in projected}
    return {**views, **placeholders}, set(placeholders) | {
        key for key, view in views.items() if isinstance(view, search_disclosure.media_disclosure.IntervalView)
    }


def linked_conversations(row, *, explicit_only=False):
    return {
        key
        for key in (
            *memory_conversation_ids(row),
            *_public_sources(row),
            *_tool_call_ids(row, explicit_only=explicit_only),
        )
        if isinstance(key, str) and key
    }


def model_messages(uid, messages, *, client=None, budget=None, attach=False):
    """Do not reuse an earlier answer as model evidence after its source changed visibility."""
    links = [linked_conversations(msg) for msg in messages]
    ids = set().union(*links)
    if not ids:
        return messages
    if client is None:
        client = _client.get_firestore_client()
    valid = {key for key in ids if names_a_document(key)}
    removed = deleted_ids(uid, valid, client=client, budget=budget)
    absent: set[str] = set()
    views, reduced = _chat_views(uid, valid - removed, client, budget, absent=absent)
    whole = views.keys() - reduced
    # Only an explicit missing snapshot with no marker clears a bare tool UUID.
    # An omitted response or a withheld conversation must still block reuse.
    visible = [
        msg
        for msg, refs in zip(messages, links)
        if refs <= whole or (refs <= whole | absent and linked_conversations(msg, explicit_only=True) <= whole)
    ]
    for msg in visible:
        if attach:
            msg['memories'] = [views[key] for key in msg.get('memories_id') or () if key in views]
        elif 'memories' in msg:
            msg['memories'] = [views[key] for item in msg['memories'] or () if (key := _field(item, 'id')) in views]
    return visible


def filter_chat_sources(
    uid: str, messages: list[dict], *, client, public: bool = False, budget=None, attach=False
) -> set[str]:
    """Preserve the answer while removing unavailable supplemental references."""
    ids = {key for msg in messages for key in memory_conversation_ids(msg) if isinstance(key, str) and key}
    removed: set[str] = set()
    verify: set[str] = set()
    if public:
        ids.update(key for msg in messages for key in _public_sources(msg) if isinstance(key, str))
        named = {key for key in ids if names_a_document(key)}
        mentioned = {key for msg in messages for key in _tool_call_ids(msg) if names_a_document(key)}
        if _source_removed(uid, named, mentioned, client=client):
            # The text can quote the source, so removing the reference is not enough for a stranger.
            raise SourceRemoved()
    else:
        cached = {
            key for msg in messages for key in _cached_sources(msg) if isinstance(key, str) and names_a_document(key)
        }
        ids.update(cached)
        if ids:
            removed = deleted_ids(uid, ids, client=client, budget=budget, compact=len(ids) >= 10)
        embedded = attach or any(
            msg.get('memories') or msg.get('evidence') or any(_block_containers(msg)) for msg in messages
        )
        verify = (ids if embedded else cached) - removed
    views, reduced = _chat_views(uid, verify, client, budget, owner_history=True)
    # Cached quotations have no line provenance. A reduced card can supply a
    # fresh attachment but never validate an old excerpt.
    removed.update(verify - views.keys())
    stale = removed | reduced
    hydrate = set()
    for msg in messages:
        if 'memories_id' in msg:
            msg['memories_id'] = [key for key in msg['memories_id'] or () if key not in removed]
            hydrate.update(msg['memories_id'])
        if not public and (attach or 'memories' in msg):
            keys = msg.get('memories_id', []) if attach else [_field(item, 'id') for item in msg['memories'] or ()]
            msg['memories'] = [views[key] for key in keys if key in views]
        if stale:
            _strip_previews(msg, stale)
        envelope = msg.get('evidence')
        if isinstance(envelope, dict) and isinstance(envelope.get('references'), list) and stale:
            refs = [ref for ref in envelope['references'] if not stale.intersection(_evidence_sources(ref))]
            msg['evidence'] = {**envelope, 'references': refs}
    return hydrate
