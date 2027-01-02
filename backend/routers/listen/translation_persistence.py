"""Listen translation writes under the processor's session lock."""

import asyncio
import logging
from typing import Any

from models.message_event import TranslationEvent
from models.transcript_segment import Translation
from utils.transcribe_store import conversations_db

logger = logging.getLogger(__name__)


async def persist_legacy(processor: Any, conversation_id: str, segment_id: str, translated_text: str) -> bool:
    conversation = (
        await processor.cache.get(conversation_id)
        if conversation_id == processor.host.state.current_conversation_id
        else await processor._load_conversation(conversation_id)
    )
    if not conversation or processor._owner_persistence_blocked():
        return False
    for index, segment in enumerate(conversation.get('transcript_segments', [])):
        if segment['id'] != segment_id:
            continue
        translations = segment.get('translations', [])
        translation = Translation(lang=processor.host.translation_language, text=translated_text).model_dump()
        replacement = next(
            (i for i, value in enumerate(translations) if value.get('lang') == processor.host.translation_language),
            None,
        )
        if replacement is None:
            translations.append(translation)
        else:
            translations[replacement] = translation
        conversation['transcript_segments'][index]['translations'] = translations
        written = await processor.host.persistence.call(
            conversations_db.update_conversation_segments,
            processor.host.request.uid,
            conversation_id,
            conversation['transcript_segments'],
            data_protection_level=(
                processor.cache.protection_level
                if conversation_id == processor.host.state.current_conversation_id
                else None
            ),
            # Opt out of the unconditional DELETE_FIELD sentinel so this live
            # write loop stays cheap when no projection is present. The segment
            # transaction still clears a projection that is actually on the
            # document (a finalize overlapping capture).
            invalidate_client_processing=False,
            segment_update_fields=('translations',),
            **processor._producer_kwargs(),
            return_segments=True,
        )
        if isinstance(written, list) and conversation_id == processor.host.state.current_conversation_id:
            processor.cache.update_segments(conversation_id, written)
            accepted = next((s for s in written if s['id'] == segment_id), None)
            if accepted is not None and not processor._owner_persistence_blocked():
                processor.host.send_event(TranslationEvent(segments=[accepted]))
            return accepted is not None
        return bool(written)
    return False


async def persist_ready(
    processor: Any, conversation_id: str, segment_id: str, translated_text: str, *, gate_enabled: bool
) -> bool | asyncio.Future[bool]:
    """Queue gated results during capture and write synchronously during the final flush."""
    coordinator = getattr(processor, 'translation_coordinator', None)
    context = coordinator.result_context(segment_id, conversation_id) if coordinator else None
    if not gate_enabled:
        if context is not None and context[1] == 'viewed_v1':
            return False
        return await persist_legacy(processor, conversation_id, segment_id, translated_text)

    provider_result = context is not None
    if context is None:
        current = await processor.cache.get(conversation_id, force_refresh=True)
        source = next(
            (s.get('text', '') for s in (current or {}).get('transcript_segments', []) if s.get('id') == segment_id),
            '',
        )
        context = (source, 'legacy', None)
    if processor._owner_persistence_blocked():
        return False
    source_text, policy_version, reservation = context
    if processor.host.state.active and not (coordinator and coordinator._flushing):
        entry = conversations_db.TranslationWrite(
            segment_id,
            source_text,
            processor.host.translation_language,
            translated_text,
            coordinator.source_language if coordinator else '',
            policy_version,
            reservation,
        )
        receipt = asyncio.get_running_loop().create_future()
        processor._ready_translations.setdefault(conversation_id, []).append((entry, receipt))
        # Provider batches wait for all receipts together, keeping the reservation live.
        # A cache hit can run inside process_loop itself and must not wait for the next tick.
        return receipt if provider_result else True
    committed = await processor.host.persistence.call(
        conversations_db.materialize_translation,
        processor.host.request.uid,
        conversation_id,
        segment_id,
        source_text,
        processor.host.translation_language,
        translated_text,
        source_hint=(coordinator.source_language if coordinator else ''),
        policy_version=policy_version,
        reservation=reservation,
        **processor._producer_kwargs(),
    )
    if processor._owner_persistence_blocked():
        return committed is not None
    if committed is not None and conversation_id == processor.host.state.current_conversation_id:
        await processor.cache.get(conversation_id, force_refresh=True)
        if not processor._owner_persistence_blocked():
            processor.host.send_event(TranslationEvent(segments=[committed]))
    return committed is not None


def discard_ready(processor: Any) -> None:
    if not getattr(processor, '_ready_translations', None):
        return
    for pending in processor._ready_translations.values():
        for _, receipt in pending:
            if not receipt.done():
                receipt.set_result(False)
    processor._ready_translations.clear()
    processor._translation_retries.clear()


async def drain_ready(processor: Any, skip: set[str] | None = None) -> None:
    for conversation_id, pending in list(processor._ready_translations.items()):
        if processor._owner_persistence_blocked():
            discard_ready(processor)
            return
        if skip and conversation_id in skip:
            continue
        try:
            committed = await processor.host.persistence.call(
                conversations_db.materialize_translations,
                processor.host.request.uid,
                conversation_id,
                [entry for entry, _ in pending],
                **processor._producer_kwargs(),
            )
        except asyncio.CancelledError:
            discard_ready(processor)
            raise
        except Exception as error:
            logger.error('Live translation batch persist failed count=%d type=%s', len(pending), type(error).__name__)
            # The commit may have succeeded before its acknowledgement was lost.
            processor._record_commit(conversation_id)
            if conversation_id not in processor._translation_retries and not processor._owner_persistence_blocked():
                processor._translation_retries.add(conversation_id)
                continue
            committed = {}
        if committed:
            processor._record_commit(conversation_id)
        processor._translation_retries.discard(conversation_id)
        del processor._ready_translations[conversation_id]
        for index, (_, receipt) in enumerate(pending):
            if not receipt.done():
                receipt.set_result(bool(committed) and index in committed)
        if (
            committed
            and conversation_id == processor.host.state.current_conversation_id
            and not processor._owner_persistence_blocked()
        ):
            try:
                await processor.cache.get(conversation_id, force_refresh=True)
                if (
                    not processor._owner_persistence_blocked()
                    and conversation_id == processor.host.state.current_conversation_id
                ):
                    processor.host.send_event(TranslationEvent(segments=list(committed.values())))
            except Exception as error:
                logger.error('Live translation delivery failed type=%s', type(error).__name__)
