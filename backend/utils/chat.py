import uuid
from datetime import datetime, timezone
from typing import Any, AsyncGenerator, Awaitable, Callable, List, Optional, Tuple

from fastapi import HTTPException

import database.chat as chat_db
import database.notifications as notification_db
import database.users as user_db
from database import voice_questions
from database.apps import record_app_usage
from models.app import App, UsageHistoryType
from models.chat import ChatSession, Message, ResponseMessage, MessageConversation
from models.notification_message import NotificationMessage
from models.transcript_segment import TranscriptSegment
from models.voice_question import VoiceQuestion, VoiceQuestionDeleted, VoiceQuestionLost
from utils.apps import get_available_app_by_id
from utils.executors import db_executor, run_blocking, sync_executor
from utils.conversation_helpers import extract_memory_ids
from utils.chat_citations import resolve_conversation_citations
from utils.llm.chat import initial_chat_message
from utils.llm.persona import initial_persona_chat_message
from utils.notifications import send_client_displayed_notification, send_client_displayed_notification_async
from utils.observability.fallback import record_fallback
from utils.other.storage import (
    get_syncing_file_temporal_signed_url_with_receipt,
    schedule_syncing_temporal_file_deletion,
)
from utils.retrieval.graph import execute_graph_chat, execute_graph_chat_stream
from utils.stt.pre_recorded import (
    postprocess_words,
    prerecorded,
    prerecorded_from_bytes,
    get_prerecorded_service,
)
from utils.stt.parakeet_request_metrics import parakeet_caller
from utils.stt.outcomes import (
    TranscriptionFailure,
    TranscriptionOutcome,
    empty_unexpected_failure,
    failure_from_exception,
)
from utils.stt.vad import VADAudioDecodeError, VADProcessingError, linear16_pcm_is_silent, vad_is_empty_strict
from utils.voice_inbox import LeadAgent, hand_off_voice_prompt
from utils.voice_questions import DELETED_FRAME, IN_PROGRESS_FRAME, answer_frame, message_frame, routed_frame
from utils.llm.usage_tracker import track_usage, set_usage_context, reset_usage_context, Features
import logging

logger = logging.getLogger(__name__)


def _log_skipped_memory(member, exc) -> None:
    logger.warning(
        'Skipping malformed memory conversation %s: %s',
        member.get('id') if isinstance(member, dict) else getattr(member, 'id', None),
        type(exc).__name__,
    )


def _log_skipped_message(record, exc) -> None:
    logger.warning(
        'Skipping malformed chat message %s: %s',
        record.get('id') if isinstance(record, dict) else None,
        type(exc).__name__,
    )


def acquire_chat_session(uid: str, app_id: Optional[str] = None):
    chat_session = chat_db.get_chat_session(uid, app_id=app_id)
    if chat_session is None:
        cs = ChatSession(id=str(uuid.uuid4()), created_at=datetime.now(timezone.utc), plugin_id=app_id)
        chat_session = chat_db.add_chat_session(uid, cs.model_dump())
    return chat_session


def initial_message_util(uid: str, app_id: Optional[str] = None, chat_session_id: Optional[str] = None):
    logger.info(f'initial_message_util {app_id}')

    # init chat session — use provided session_id if available, otherwise acquire by app_id
    if chat_session_id:
        chat_session = chat_db.get_chat_session_by_id(uid, chat_session_id)
        if chat_session is None:
            raise HTTPException(status_code=404, detail='Chat session not found')
    else:
        chat_session = acquire_chat_session(uid, app_id=app_id)

    # Load previous messages — session-scoped when session_id is provided, app-scoped otherwise
    if chat_session_id:
        prev_messages = list(reversed(chat_db.get_messages(uid, limit=5, chat_session_id=chat_session_id)))
    else:
        prev_messages = list(reversed(chat_db.get_messages(uid, limit=5, app_id=app_id)))
    logger.info(f'initial_message_util returned {len(prev_messages)} prev messages for {app_id}')

    # Skip malformed/legacy stored messages rather than 500 the whole initial-message call —
    # the class already fixed for the list and send paths via Message.deserialize_many_safe (#8882).
    prev_messages_safe = Message.deserialize_many_safe(prev_messages, on_error=_log_skipped_message)

    app = get_available_app_by_id(app_id, uid)
    # A malformed/legacy stored app doc must read as app-unavailable, not 500 initial-message.
    app = App.deserialize_safe(app) if app else None

    text: str
    if app and app.is_a_persona():
        text = initial_persona_chat_message(uid, app, prev_messages_safe)
    else:
        prev_messages_str = ''
        if prev_messages_safe:
            prev_messages_str = 'Previous conversation history:\n'
            prev_messages_str += Message.get_messages_as_string(prev_messages_safe)
        logger.info(f'initial_message_util {len(prev_messages_str)} {app_id}')
        text = initial_chat_message(uid, app, prev_messages_str)

    ai_message = Message(
        id=str(uuid.uuid4()),
        text=text,
        created_at=datetime.now(timezone.utc),
        sender='ai',
        app_id=app_id,
        from_external_integration=False,
        type='text',
        memories_id=[],
        chat_session_id=chat_session['id'],
    )
    chat_db.add_message(uid, ai_message.model_dump())
    chat_db.add_message_to_chat_session(uid, chat_session['id'], ai_message.id)
    return ai_message


def resolve_voice_message_language(uid: str, request_language: Optional[str]) -> str:
    """
    Determine language selection for voice message transcription.

    Returns a single language string: either a specific language code (e.g., 'en', 'es')
    or 'multi' for auto-detection mode.
    """
    if request_language:
        normalized = request_language.strip()
        if normalized:
            request_lower = normalized.lower()
            if request_lower == 'auto' or request_lower == 'multi':
                return 'multi'
            return normalized

    user_language = user_db.get_user_language_preference(uid)
    if user_language:
        transcription_prefs = user_db.get_user_transcription_preferences(uid)
        single_language_mode = transcription_prefs.get('single_language_mode', False)
        if single_language_mode:
            return user_language
        return 'multi'

    return 'multi'


def _prepare_voice_message_url(path: str, uid: str):
    """Create a signed input URL and retain its exact-generation cleanup receipt."""
    return get_syncing_file_temporal_signed_url_with_receipt(path, uid)


def _validated_wav_is_silent(path: str, *, provider: str) -> bool:
    """Return strict VAD silence without converting decode failures to silence."""

    try:
        return vad_is_empty_strict(path)
    except VADAudioDecodeError as error:
        raise TranscriptionFailure(
            TranscriptionOutcome.INVALID_INPUT,
            provider=provider,
            retryable=False,
        ) from error
    except Exception as error:
        raise TranscriptionFailure(TranscriptionOutcome.UPSTREAM_ERROR, provider=provider) from error


def _transcribe_voice_message_url(
    url: str,
    path: str,
    language: str,
    detect_language: bool = True,
    *,
    return_provider: bool = False,
) -> Any:
    """Run the synchronous prerecorded-STT pipeline for one signed URL."""
    provider, stt_language, stt_model = get_prerecorded_service(language)
    served_provider = provider
    served_model = stt_model
    is_multi = stt_language == 'multi'
    wants_language = is_multi and detect_language
    try:
        with parakeet_caller('voice_message'):
            result = prerecorded(
                url,
                diarize=False,
                language=stt_language,
                return_language=wants_language,
                model=stt_model,
                **({"return_provider": True} if return_provider else {}),
            )
        if return_provider:
            words_result, served_provider, served_model = result
        else:
            words_result = result
        if wants_language:
            words, detected_language = words_result
        else:
            words = words_result
            detected_language = stt_language
        provider = served_provider
    except Exception as error:
        failure = failure_from_exception(error, provider=provider)
        logger.warning(
            'Voice message transcription failed: outcome=%s provider=%s retryable=%s',
            failure.outcome.value,
            failure.provider,
            failure.retryable,
        )
        raise failure from error

    if not words:
        raise empty_unexpected_failure(provider)
    try:
        transcript_segments: List[TranscriptSegment] = postprocess_words(words, 0)
    except Exception as error:
        raise TranscriptionFailure(TranscriptionOutcome.UPSTREAM_ERROR, provider=provider) from error
    del words
    if not transcript_segments:
        raise empty_unexpected_failure(provider)

    text = " ".join([segment.text for segment in transcript_segments]).strip()
    transcript_segments.clear()
    if len(text) == 0:
        raise empty_unexpected_failure(provider)

    if return_provider:
        return text, detected_language, served_provider, served_model
    return text, detected_language


def transcribe_voice_message_segment(
    path: str,
    uid: str,
    language: str = 'multi',
    detect_language: bool = True,
    *,
    return_provider: bool = False,
) -> Any:
    if not language:
        language = resolve_voice_message_language(uid, None)
    provider, provider_language, provider_model = get_prerecorded_service(language)
    url, cleanup_receipt = _prepare_voice_message_url(path, uid)
    try:
        if _validated_wav_is_silent(path, provider=provider):
            detected_language = provider_language if provider_language != 'multi' else None
            if return_provider:
                return None, detected_language, provider, provider_model
            return None, detected_language

        return _transcribe_voice_message_url(
            url, path, language, detect_language, **({"return_provider": True} if return_provider else {})
        )
    finally:
        # This worker owns the actual VAD/download/provider lifecycle. If an
        # async caller is cancelled, its executor thread still runs to this
        # boundary before the sole staged generation becomes eligible for cleanup.
        schedule_syncing_temporal_file_deletion(cleanup_receipt)


def transcribe_pcm_bytes(
    audio_bytes: bytes,
    uid: str,
    language: str = 'multi',
    encoding: str = 'linear16',
    sample_rate: int = 16000,
    channels: int = 1,
    keywords: Optional[List[str]] = None,
    *,
    return_provider: bool = False,
) -> Any:
    """Transcribe raw PCM audio bytes through the selected pre-recorded STT provider.

    Skips GCS upload and WAV conversion for maximum speed.
    Used by desktop PTT batch mode.
    """
    if not language:
        language = resolve_voice_message_language(uid, None)

    provider, stt_language, stt_model = get_prerecorded_service(language)
    is_multi = stt_language == 'multi'

    if encoding == 'linear16':
        try:
            if linear16_pcm_is_silent(audio_bytes, sample_rate=sample_rate, channels=channels):
                if return_provider:
                    return None, stt_language if not is_multi else None, provider, stt_model
                return None, stt_language if not is_multi else None
        except VADAudioDecodeError as error:
            raise TranscriptionFailure(
                TranscriptionOutcome.INVALID_INPUT,
                provider=provider,
                retryable=False,
            ) from error
        except VADProcessingError as error:
            raise TranscriptionFailure(TranscriptionOutcome.UPSTREAM_ERROR, provider=provider) from error

    served_provider = provider
    served_model = stt_model
    try:
        with parakeet_caller('voice_message'):
            result = prerecorded_from_bytes(
                audio_bytes,
                sample_rate=sample_rate,
                diarize=False,
                encoding=encoding,
                channels=channels,
                language=stt_language,
                model=stt_model,
                **({"return_language": True} if is_multi else {}),
                keywords=keywords,
                **({"return_provider": True} if return_provider else {}),
            )
        if return_provider:
            words_result, served_provider, served_model = result
        else:
            words_result = result
        if is_multi:
            words, detected_language = words_result
        else:
            words = words_result
            detected_language = stt_language
        provider = served_provider
    except Exception as error:
        raise failure_from_exception(error, provider=provider) from error

    if not words:
        raise empty_unexpected_failure(provider)

    try:
        transcript_segments: List[TranscriptSegment] = postprocess_words(words, 0)
    except Exception as error:
        raise TranscriptionFailure(TranscriptionOutcome.UPSTREAM_ERROR, provider=provider) from error
    del words
    if not transcript_segments:
        raise empty_unexpected_failure(provider)

    text = " ".join([segment.text for segment in transcript_segments]).strip()
    transcript_segments.clear()
    if len(text) == 0:
        raise empty_unexpected_failure(provider)

    if return_provider:
        return text, detected_language, served_provider, served_model
    return text, detected_language


def process_voice_message_segment(
    path: str,
    uid: str,
    language: str = 'multi',
):
    if not language:
        language = resolve_voice_message_language(uid, None)
    text, _detected_language = transcribe_voice_message_segment(path, uid, language)
    if text is None:
        return []

    # create message
    message = Message(
        id=str(uuid.uuid4()), text=text, created_at=datetime.now(timezone.utc), sender='human', type='text'
    )
    chat_db.add_message(uid, message.model_dump(), voice_upload=True)

    # not support plugin
    app = None
    app_id = None

    messages = list(
        reversed(Message.deserialize_many_safe(chat_db.get_messages(uid, limit=10), on_error=_log_skipped_message))
    )
    with track_usage(uid, Features.CHAT):
        response, ask_for_nps, memories = execute_graph_chat(uid, messages, app)  # app
    memories_id = extract_memory_ids(memories) if memories else []
    ai_message = Message(
        id=str(uuid.uuid4()),
        text=response,
        created_at=datetime.now(timezone.utc),
        sender='ai',
        app_id=app_id,
        type='text',
        memories_id=memories_id,
    )
    chat_db.add_message(uid, ai_message.model_dump())
    # Same defensive conversion as process_message — raw members can be dicts
    # or live objects; assigning them untyped breaks model_dump() serialization.
    ai_message.memories = MessageConversation.safe_build_many(memories[:5], on_error=_log_skipped_memory)
    if app_id:
        record_app_usage(uid, app_id, UsageHistoryType.chat_message_sent, message_id=ai_message.id)

    ai_message_resp = ai_message.model_dump()

    ai_message_resp['ask_for_nps'] = ask_for_nps

    # send notification
    send_chat_message_notification(uid, "omi", "omi", ai_message.text, ai_message.id)

    return [message.model_dump(), ai_message_resp]


CHAT_STREAM_ERROR_TEXT = "Sorry, something went wrong while generating a response. Please try again."


def _new_stream_error_message(app_id: Optional[str], chat_session: Optional[ChatSession]) -> Message:
    """Construct (but do not persist) the canned fallback AI message."""
    ai_message = Message(
        id=str(uuid.uuid4()),
        text=CHAT_STREAM_ERROR_TEXT,
        created_at=datetime.now(timezone.utc),
        sender='ai',
        app_id=app_id,
        type='text',
    )
    if chat_session:
        ai_message.chat_session_id = chat_session.id
    return ai_message


def build_stream_error_reply(
    uid: str,
    app_id: Optional[str] = None,
    chat_session: Optional[ChatSession] = None,
    question: Optional[VoiceQuestion] = None,
) -> ResponseMessage:
    """Persist and return a graceful fallback AI reply for a chat turn that
    failed mid-stream without producing an answer.

    Without this, the SSE stream ends as a clean 200 with no ``done:`` frame and
    every client renders a blank assistant bubble. Mirrors
    ``_build_quota_exceeded_reply``: the reply is persisted so the message the
    client renders from the ``done:`` frame stays consistent with server-side
    history (clients persist what they receive). The user's message is already
    persisted by the caller, so only the AI reply is saved here. The raw
    exception is logged upstream in ``execute_*_chat_stream`` and is never
    surfaced to the client.
    """
    ai_message = _new_stream_error_message(app_id, chat_session)
    # Persist before linking: a failed write must not leave a dangling session id.
    if question:
        ai_message.id = question.answer_id
        voice_questions.store_answer(question, ai_message.model_dump(), failed=True)
    else:
        chat_db.add_message(uid, ai_message.model_dump())
    if chat_session:
        chat_db.add_message_to_chat_session(uid, chat_session.id, ai_message.id)
    return ResponseMessage(**ai_message.model_dump(), ask_for_nps=False)


async def emit_stream_error_fallback(
    uid: str,
    app_id: Optional[str],
    chat_session: Optional[ChatSession],
    *,
    label: str,
    error_recorded: bool,
    reason: Optional[str] = None,
    route: Optional[str] = None,
    question: Optional[VoiceQuestion] = None,
) -> str:
    """Build the SSE ``done:`` frame for a chat stream that ended without an answer.

    The pipeline failed mid-stream (raw error already logged in
    ``execute_*_chat_stream``); this emits a graceful fallback so every client
    renders real text instead of a blank bubble. ``label`` distinguishes the
    calling surface (e.g. ``'chat'`` / ``'voice_chat'``) in server-side logs.

    This is a fail-open correctness degrade (real LLM answer -> canned text), so
    it records the shared fallback metric exactly once. Normal path persists the
    reply and reports ``degraded``; if the Firestore write itself fails we still
    emit an in-memory ``done:`` frame (unpersisted -- client/server history
    diverges for this turn) and report ``exhausted``. Returns the full
    ``"done: ...\\n\\n"`` frame.
    """
    resolved_reason = reason or ('stream_error' if error_recorded else 'empty_answer')
    resolved_route = route or 'unknown'
    logger.error(
        '%s stream ended without an answer uid=%s reason=%s route=%s (error=%s)',
        label,
        uid,
        resolved_reason,
        resolved_route,
        error_recorded,
    )
    try:
        fallback = await run_blocking(db_executor, build_stream_error_reply, uid, app_id, chat_session, question)
        outcome = 'degraded'
    except VoiceQuestionDeleted:
        return DELETED_FRAME
    except VoiceQuestionLost:
        return IN_PROGRESS_FRAME
    except Exception as persist_exc:
        logger.error('%s stream fallback persistence failed for uid=%s: %s', label, uid, type(persist_exc).__name__)
        ai_message = _new_stream_error_message(app_id, chat_session)
        fallback = ResponseMessage(**ai_message.model_dump(), ask_for_nps=False)
        outcome = 'exhausted'
    record_fallback(
        component='other',
        from_mode='llm_answer',
        to_mode='canned_reply',
        reason='other',
        outcome=outcome,
    )
    return answer_frame(fallback, question, failed=True)


async def _current_chat_session(uid: str) -> Optional[ChatSession]:
    chat_session = await run_blocking(db_executor, chat_db.get_chat_session, uid)
    return ChatSession(**chat_session) if chat_session else None


async def _chat_session_of(uid: str, message: Message) -> Optional[ChatSession]:
    """The chat the question was asked in, also when the user has started a new one since."""
    if not message.chat_session_id:
        return None
    chat_session = await run_blocking(db_executor, chat_db.get_chat_session_by_id, uid, message.chat_session_id)
    return ChatSession(**chat_session) if chat_session else None


async def _save_voice_question(
    path: str,
    uid: str,
    language: str,
    lead_agent: Optional[LeadAgent],
    question: Optional[VoiceQuestion],
) -> Optional[Tuple[Message, Optional[ChatSession]]]:
    """Transcribe and save the question; None when nobody spoke."""
    if not language:
        language = await run_blocking(db_executor, resolve_voice_message_language, uid, None)

    # The synchronous consumer owns cleanup so client cancellation cannot
    # schedule deletion while its worker is still downloading or transcribing.
    text, _detected_language = await run_blocking(
        sync_executor,
        transcribe_voice_message_segment,
        path,
        uid,
        language,
        detect_language=False,
    )
    if text is None:
        return None

    # create message
    message = Message(
        id=question.message_id if question else str(uuid.uuid4()),
        text=text,
        created_at=datetime.now(timezone.utc),
        sender='human',
        type='text',
    )
    if lead_agent:
        message.routed_to_agent_key_id = lead_agent.key_id
        message.routed_to_agent_name = lead_agent.name
        message.delivery_status = 'pending'

    chat_session = await _current_chat_session(uid)
    if chat_session:
        message.chat_session_id = chat_session.id
        await run_blocking(db_executor, chat_db.add_message_to_chat_session, uid, chat_session.id, message.id)

    if question:
        await run_blocking(
            db_executor,
            voice_questions.store_question,
            question,
            message.model_dump(),
            routed=lead_agent is not None,
        )
    else:
        # A routed prompt is acknowledged by message id, so its document carries that id.
        document_id = {'document_id': message.id} if lead_agent else {}
        await run_blocking(
            db_executor, chat_db.add_message, uid, message.model_dump(), voice_upload=True, **document_id
        )

    from database.voice_chat_wake import publish_voice_message

    await publish_voice_message(uid, message.id)
    if lead_agent:
        # Before the first yield: a client that hangs up must not cancel the hand-off.
        await hand_off_voice_prompt(uid, lead_agent, message.id, message.text, message.created_at)
    return message, chat_session


async def process_voice_message_segment_stream(
    path: str,
    uid: str,
    language: str = 'multi',
    platform: Optional[str] = None,
    *,
    register_answer: Callable[[str, Callable[[], Awaitable[int]]], None],
    lead_agent: Optional[LeadAgent] = None,
    question: Optional[VoiceQuestion] = None,
    stored_question: Optional[Message] = None,
) -> AsyncGenerator[str, None]:
    """``question`` is set when the app named it; ``stored_question`` when an earlier upload already saved it."""
    if stored_question:
        message = stored_question
        chat_session = await _chat_session_of(uid, message)
    else:
        asked = await _save_voice_question(path, uid, language, lead_agent, question)
        if asked is None:
            return
        message, chat_session = asked

    # stream
    yield message_frame(message)

    if lead_agent:
        yield routed_frame(message)
        return

    # not support plugin
    app = None
    app_id = None

    async def process_message(response: str, callback_data: dict):
        memories = callback_data.get('memories_found', [])
        ask_for_nps = callback_data.get('ask_for_nps', False)
        langsmith_run_id = callback_data.get('langsmith_run_id')
        prompt_name = callback_data.get('prompt_name')
        prompt_commit = callback_data.get('prompt_commit')
        response, memories = resolve_conversation_citations(response, memories)
        memories_id = extract_memory_ids(memories)
        ai_message = Message(
            id=question.answer_id if question else str(uuid.uuid4()),
            text=response,
            created_at=datetime.now(timezone.utc),
            sender='ai',
            app_id=app_id,
            type='text',
            memories_id=memories_id,
            langsmith_run_id=langsmith_run_id,  # Store run_id for feedback tracking
            prompt_name=prompt_name,  # LangSmith prompt name for versioning
            prompt_commit=prompt_commit,  # LangSmith prompt commit for traceability
        )

        chat_session = await (_chat_session_of(uid, message) if question else _current_chat_session(uid))
        if chat_session:
            ai_message.chat_session_id = chat_session.id

        # Persist the message document before linking it into the session so a
        # failed write never leaves a dangling id in the session's message_ids.
        if question:
            await run_blocking(
                db_executor,
                voice_questions.store_answer,
                question,
                ai_message.model_dump(),
                failed=bool(callback_data.get('error')),
            )
        else:
            await run_blocking(db_executor, chat_db.add_message, uid, ai_message.model_dump())
        if chat_session:
            await run_blocking(db_executor, chat_db.add_message_to_chat_session, uid, chat_session.id, ai_message.id)
        # Convert memories defensively — a non-mapping member or a doc missing
        # structured/created_at must not raise here: add_message already
        # persisted this id, and a throw abandons the write while a fresh
        # in-memory id desyncs the client from the stored document.
        ai_message.memories = MessageConversation.safe_build_many(memories[:5], on_error=_log_skipped_memory)

        if app_id:
            await run_blocking(
                db_executor, record_app_usage, uid, app_id, UsageHistoryType.chat_message_sent, message_id=ai_message.id
            )

        return ai_message, ask_for_nps

    messages = list(
        reversed(
            Message.deserialize_many_safe(
                await run_blocking(
                    db_executor,
                    chat_db.get_messages,
                    uid,
                    limit=10,
                    chat_session_id=chat_session.id if chat_session else None,
                ),
                on_error=_log_skipped_message,
            )
        )
    )
    if stored_question:
        # Resumed: the question is the last thing asked, and a failed first answer is not part of it.
        earlier = {message.id, question.answer_id if question else None}
        messages = [m for m in messages if m.id not in earlier] + [message]
    callback_data = {}
    answered = False
    streamed_terminal_error = False
    # Set usage context for streaming (can't use 'with' across yields)
    usage_token = set_usage_context(uid, Features.CHAT)

    async def emit_voice_done_frame(response: str):
        """Persist and register the answer push before a client can close at done."""
        persist_outcome = 'degraded'
        try:
            ai_message, ask_for_nps = await process_message(response, callback_data)
        except VoiceQuestionDeleted:
            return DELETED_FRAME
        except VoiceQuestionLost:
            return IN_PROGRESS_FRAME
        except Exception as persist_exc:
            logger.error(
                'voice_chat stream terminal answer persistence failed for uid=%s: %s',
                uid,
                type(persist_exc).__name__,
            )
            persist_outcome = 'exhausted'
            ai_message = Message(
                id=str(uuid.uuid4()),
                text=response,
                created_at=datetime.now(timezone.utc),
                sender='ai',
                app_id=app_id,
                type='text',
            )
            if chat_session:
                ai_message.chat_session_id = chat_session.id
            ask_for_nps = False
        response_message = ResponseMessage(**ai_message.model_dump())
        response_message.ask_for_nps = ask_for_nps
        if callback_data.get('error'):
            record_fallback(
                component='other',
                from_mode='llm_answer',
                to_mode='canned_reply',
                reason='other',
                outcome=persist_outcome,
            )
        elif persist_outcome == 'exhausted':
            record_fallback(
                component='other',
                from_mode='llm_answer',
                to_mode='canned_reply',
                reason='other',
                outcome='exhausted',
            )

        async def notify_answer():
            return await send_chat_message_notification_async(uid, "omi", "omi", ai_message.text, ai_message.id)

        failed = bool(callback_data.get('error'))
        # A kept question is sent again on every connection: only its first failure is worth a push.
        if not (failed and stored_question):
            register_answer(ai_message.id, notify_answer)
        return answer_frame(response_message, question, failed=failed)

    try:
        async for chunk in execute_graph_chat_stream(
            uid,
            messages,
            app,
            cited=False,
            callback_data=callback_data,
            platform=platform,
            voice_message_id=message.id,
        ):
            if chunk:
                if chunk.startswith('error: '):
                    streamed_terminal_error = True
                    # Flutter returns on error without draining a later done: frame, and
                    # also overwrites a preceding done: message when a plain-text error:
                    # arrives. Persist/record the staged failure as done: and suppress the
                    # error frame so history and UI stay on the typed terminal reply.
                    response = callback_data.get('answer')
                    if response and not answered:
                        done_frame = await emit_voice_done_frame(response)
                        answered = True
                        yield done_frame
                        continue
                data = chunk.replace("\n", "__CRLF__")
                yield f'{data}\n\n'

            else:
                response = callback_data.get('answer')
                if response and not answered:
                    done_frame = await emit_voice_done_frame(response)
                    answered = True
                    yield done_frame

        if not answered:
            response = callback_data.get('answer')
            if response:
                done_frame = await emit_voice_done_frame(response)
                yield done_frame
            else:
                if streamed_terminal_error:
                    logger.error(
                        'voice_chat stream ended without an answer uid=%s reason=%s route=%s (error=%s)',
                        uid,
                        callback_data.get('error') or 'stream_failure',
                        callback_data.get('route') or 'unknown',
                        True,
                    )
                yield await emit_stream_error_fallback(
                    uid,
                    app_id,
                    chat_session,
                    label='voice_chat',
                    error_recorded=bool(callback_data.get('error')),
                    reason=callback_data.get('error'),
                    route=callback_data.get('route'),
                    question=question,
                )
    finally:
        reset_usage_context(usage_token)

    return


def _chat_message_notification(
    app_id: str,
    message: str,
    message_id: str,
) -> NotificationMessage:
    return NotificationMessage(
        id=message_id,
        text=message,
        plugin_id=app_id,
        from_integration='true',
        type='text',
        notification_type='plugin',
        navigate_to=f'/chat/{app_id}',
    )


def send_chat_message_notification(user_id: str, app_name: str, app_id: str, message: str, message_id: str):
    ai_message = _chat_message_notification(app_id, message, message_id)
    send_client_displayed_notification(
        user_id, app_name + ' says', message, NotificationMessage.get_message_as_dict(ai_message)
    )


async def send_chat_message_notification_async(
    user_id: str,
    app_name: str,
    app_id: str,
    message: str,
    message_id: str,
) -> int:
    """Async notification boundary for streaming chat responses."""
    ai_message = _chat_message_notification(app_id, message, message_id)
    return await send_client_displayed_notification_async(
        user_id,
        app_name + ' says',
        message,
        NotificationMessage.get_message_as_dict(ai_message),
    )
