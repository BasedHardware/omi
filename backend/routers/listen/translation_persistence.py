"""Listen translation writes under the processor's session lock."""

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


async def drain_ready(processor: Any) -> None:
    for conversation_id, pending in list(processor._ready_translations.items()):
        if processor._owner_persistence_blocked():
            return
        try:
            committed = await processor.host.persistence.call(
                conversations_db.materialize_translations,
                processor.host.request.uid,
                conversation_id,
                [entry for entry, _ in pending],
                **processor._producer_kwargs(),
            )
        except Exception as error:
            logger.error('Live translation batch persist failed count=%d type=%s', len(pending), type(error).__name__)
            continue  # Keep the entire batch and its reservation until a confirmed result.
        del processor._ready_translations[conversation_id]
        for index, (_, receipt) in enumerate(pending):
            if not receipt.done():
                receipt.set_result(index in committed)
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
