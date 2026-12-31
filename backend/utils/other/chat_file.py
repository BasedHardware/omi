from utils.generated_compute import require_generated_compute, generated_compute_configured
import base64
from io import BytesIO
import logging
import math
import mimetypes
import re
import time
import uuid
from pathlib import Path
from types import MappingProxyType
from typing import Any, Callable, Dict, List, Mapping, NoReturn, Optional, Protocol, Sequence, Tuple, Union, cast

import openai
from openai import AsyncOpenAI
from openai.types.chat import (
    ChatCompletionContentPartParam,
    ChatCompletionMessageParam,
)
from PIL import Image, UnidentifiedImageError
from pydantic import ValidationError

import database.chat as chat_db
import database.users as users_db
from database import legal_holds
from models.chat import ChatFileVideo, ChatSession, FileChat, chat_file_is_document
from utils import encryption
from utils.executors import db_executor, run_blocking
from utils.llm.gateway_client import (
    file_chat_auto_lane_id,
    file_chat_feature_header,
    get_file_chat_gateway_async_client,
    get_file_chat_gateway_sync_client,
    is_gateway_model_not_found,
    should_route_features_through_gateway,
)
from utils.llm.model_config import LUNA_MODEL
from utils.observability.fallback import record_fallback
from utils.media.document_text import (
    UnreadableDocumentError,
    read_document_text,
    share_question_text,
    unreadable_reply,
)

logger = logging.getLogger(__name__)

# Images stay on the live-verified vision lane (image_url). Documents use a separate
# documents lane: a PDF goes as a file part ({type:file,file:{file_id}}). Chat Completions
# refuses every other type there (probe 2026-12-25, gpt-6-luna: "Expected a file with an
# application/pdf MIME type"), so their text is read at upload and sent as a text part.
# In gateway feature mode both are omi:auto:file-chat-* lanes, so the model call
# lands in the gateway ledger; OpenAI Files upload/download stays direct
# (file bytes/file_id lifecycle, no model tokens).
_FILE_CHAT_VISION_MODEL = LUNA_MODEL
_FILE_CHAT_DOCUMENT_MODEL = LUNA_MODEL
_FILE_CHAT_COMPLETION_TOKENS = 2048


class UnsupportedChatFileError(Exception):
    """A chat attachment this pipeline cannot process.

    The upload routes own the client contract: a file type we cannot handle is bad request
    input, not a server fault. Without this, PIL (an iPhone .heic photo has no decoder) and
    OpenAI Files (an .ogg voice note is not an accepted extension) escape as 500s.
    """


class StaleChatFileError(Exception):
    """Provider file_id is gone or no longer readable (deleted / 404)."""


class ProviderRejectedChatFileError(Exception):
    """Provider 4xx on the Chat Completions file request, before any tokens."""


def _unsupported_chat_file_error(file_path: Union[str, Path]) -> UnsupportedChatFileError:
    suffix = Path(file_path).suffix.lstrip('.').lower()
    label = f"'{suffix}' files are" if suffix else "this file type is"
    return UnsupportedChatFileError(f"Unsupported attachment: {label} not supported in chat.")


def _is_pdf(name: str, mime_type: str) -> bool:
    suffix = Path(name).suffix.lower()
    return suffix == '.pdf' or (not suffix and mime_type == 'application/pdf')


def stored_file_row(file: FileChat, upload_result: Dict[str, Any], uid: str) -> Dict[str, Any]:
    """The Firestore row for an uploaded file, with a document's text encrypted like chat text.

    ``document_text`` is not a FileChat field on purpose: no client response can carry it.
    Empty means the file gave no text; missing means it was never read (a PDF, an image, or
    a file uploaded before the text was kept).
    """
    row = file.model_dump()
    text = upload_result.get('document_text')
    if text is not None:
        row['document_text'] = encryption.encrypt(text, uid) if text else ''
    return row


def safe_file_chats(files_data: List[Dict[str, Any]]) -> List[FileChat]:
    """Build FileChat objects from raw file docs, skipping (not raising on) a malformed one.

    A legacy or partial file document (missing openai_file_id, mime_type, created_at, ...) must not
    500 the whole chat-file flow. Skip such a record, logging the file id and offending field names,
    mirroring utils.apps._safe_build_app.
    """
    files: List[FileChat] = []
    for f in files_data:
        try:
            files.append(FileChat(**f))
        except ValidationError as e:
            logger.warning(
                "Skipping malformed chat file %s: %s",
                f.get('id'),
                [err['loc'][0] for err in e.errors()],
            )
    return files


def _openai_file_ids(files_data: List[Dict[str, Any]]) -> List[str]:
    """Collect openai_file_id values from raw file docs without Pydantic validation.

    Cleanup must delete provider objects even when a legacy doc fails FileChat validation
    (e.g. missing mime_type/created_at) — otherwise Firestore wipe orphans the OpenAI file.
    """
    ids: List[str] = []
    for f in files_data:
        openai_file_id = f.get('openai_file_id')
        if isinstance(openai_file_id, str) and openai_file_id:
            ids.append(openai_file_id)
        video = f.get('video')
        strip_file_id = video.get('strip_file_id') if isinstance(video, dict) else None
        if isinstance(strip_file_id, str) and strip_file_id:
            ids.append(strip_file_id)
    return ids


def delete_session_files(uid: str, chat_session_id: str) -> None:
    """Only delete attachments when their last session link goes away, and keep all under a legal hold.

    A row is the only record of its provider file, so it stays until that file is gone and the
    account wipe tries it again. The text we read from the file goes at once, and the chat's link to it.
    """
    file_ids = list((chat_db.get_chat_session_by_id(uid, chat_session_id) or {}).get('file_ids') or [])
    # get_chat_files with no ids answers with every file the account owns.
    if not file_ids:
        return
    try:
        legal_holds.assert_account_deletion_permitted(uid)
    except legal_holds.LegalHoldActive:
        # The chat still disappears for the user; the files stay until the account is erased.
        logger.info('chat files kept under a legal hold count=%d', len(file_ids))
        return
    shared_ids = chat_db.get_shared_file_ids(uid, chat_session_id, file_ids)
    unshared_ids = [fid for fid in file_ids if fid not in shared_ids]
    if not unshared_ids:
        chat_db.remove_files_from_chat_session(uid, chat_session_id, file_ids)
        return

    files = chat_db.get_chat_files(uid, unshared_ids)
    # The text goes before the link, because a repeated delete finds the files by that link.
    chat_db.remove_file_text(uid, files)
    chat_db.remove_files_from_chat_session(uid, chat_session_id, file_ids)
    left = set(FileChatTool.cleanup(_openai_file_ids(files)))
    chat_db.delete_multi_files(uid, [row for row in files if not left.intersection(_openai_file_ids([row]))])


# The wipe task's dispatch deadline is 1500 s (cloud_tasks.DISPATCH_DEADLINE_SECONDS).
_ACCOUNT_WIPE_BUDGET_SECONDS = 600.0
# Well inside the wipe's 180 s claim, with room for one slow delete.
_CLAIM_RENEW_SECONDS = 30.0


def delete_all_chat_files(uid: str, *, keep_claim: Callable[[], None]) -> int:
    """Account wipe step. Returns how many files are still at the provider.

    Their ids move to the deletion record, because the rest of the wipe removes the
    rows. The wipe is not complete until that list is empty, and each retry works on it.
    An attempt spends a bounded time here, so the rest of the wipe fits its task deadline.
    ``keep_claim`` renews the wipe's claim on the way; what it raises ends the step, and
    the ids are still on the rows or the record.
    """
    pending = users_db.get_pending_chat_provider_files(uid)
    file_ids = list(dict.fromkeys([*pending, *_openai_file_ids(chat_db.get_chat_files(uid))]))
    left = FileChatTool.cleanup(file_ids, budget_seconds=_ACCOUNT_WIPE_BUDGET_SECONDS, keep_claim=keep_claim)
    if left != pending:
        users_db.set_pending_chat_provider_files(uid, left)
    return len(left)


_async_openai: AsyncOpenAI | None = None


def download_owned_chat_file(uid: str, file_id: str, *, max_bytes: int) -> bytes:
    """Resolve and bound bytes for a file owned by the current user."""
    rows = chat_db.get_chat_files(uid, [file_id])
    if len(rows) != 1:
        raise PermissionError('Owned file unavailable')
    data = bytearray()
    with _get_sync_openai().files.with_streaming_response.content(rows[0]['openai_file_id']) as response:
        for chunk in response.iter_bytes():
            data.extend(chunk)
            if len(data) > max_bytes:
                raise ValueError('Owned file too large')
    return bytes(data)


def _get_async_openai() -> AsyncOpenAI:
    global _async_openai
    if _async_openai is None:
        _async_openai = AsyncOpenAI(timeout=120.0, max_retries=1)
    return _async_openai


def _get_sync_openai() -> Any:
    """Injectable seam around the OpenAI module's lazy synchronous client."""
    return openai


def _file_chat_gateway_enabled() -> bool:
    """Whether the model call uses the gateway file-chat lanes.

    A misconfigured prod rollout (should_route_features_through_gateway raising)
    must not break file chat: it degrades to the direct kill-switch path exactly
    like FEATURE_MODE=off.
    """
    try:
        return should_route_features_through_gateway()
    except RuntimeError:
        return False


def _reraise_provider_file_error(error: Exception) -> NoReturn:
    if isinstance(error, openai.NotFoundError):
        raise StaleChatFileError("Unsupported attachment: the uploaded file is no longer available.") from error
    if isinstance(error, openai.BadRequestError):
        raise ProviderRejectedChatFileError("The file could not be processed.") from error
    raise error


def _completion_model(files: List[FileChat]) -> str:
    """Model id for the completions call: a gateway lane id in gateway mode."""
    documents = bool(files) and any(f.is_document() for f in files)
    if _file_chat_gateway_enabled():
        return file_chat_auto_lane_id(pdf=documents)
    return _direct_completion_model(files)


def _direct_completion_model(files: List[FileChat]) -> str:
    """Provider model for the feature-off and compatibility fallback paths."""
    documents = bool(files) and any(f.is_document() for f in files)
    if documents:
        return _FILE_CHAT_DOCUMENT_MODEL
    return _FILE_CHAT_VISION_MODEL


def _record_gateway_file_chat_fallback(outcome: str) -> None:
    """Record the terminal result of an admitted gateway compatibility fallback."""
    record_fallback(
        component='llm_gateway',
        from_mode='gateway_file_chat',
        to_mode='direct_file_chat',
        reason='capability_mismatch',
        outcome=outcome,
        log=logger,
    )


class _StreamingCallbackProtocol(Protocol):
    """Structural protocol for streaming callbacks (AsyncStreamingCallback in retrieval.agentic)."""

    def put_data_nowait(self, text: str) -> None: ...

    async def put_data(self, text: str) -> None: ...

    def end_nowait(self) -> None: ...

    async def end(self) -> None: ...


class File:
    def __init__(self, file_path: Union[str, Path]) -> None:
        self.file_path = Path(file_path)
        self.file_id: Optional[str] = None
        self.thumbnail_path = ""
        self.thumbnail_name = ""
        self.mime_type = ""
        self.file_name = ""
        self.purpose = "user_data"

    def generate_thumbnail(self, size: Tuple[int, int] = (128, 128)) -> None:
        with Image.open(self.file_path) as img:
            file_name = Path(self.file_path).stem  # File name without extension
            assert img.format is not None  # PIL.Image opened from a path always has a format
            file_format = img.format.lower()

            img.thumbnail(size)
            self.thumbnail_name = self._to_snake_case(f"{file_name}_thumbnail.{file_format}")

            thumb_path = self.file_path.parent / self.thumbnail_name

            img.save(thumb_path, format=img.format)
            self.thumbnail_path = str(thumb_path)

    def get_mime_type(self) -> None:
        mime_type, _ = mimetypes.guess_type(self.file_path)
        self.mime_type = str(mime_type)

    def is_image(self) -> bool:
        return self.mime_type.startswith("image")

    def is_document(self) -> bool:
        return chat_file_is_document(str(self.file_path), self.mime_type)

    @staticmethod
    def _to_snake_case(string: str) -> str:
        string = re.sub(r"[\s\-]+", "_", string)
        # Add an underscore before any capital letter that is preceded by a lowercase or digit
        string = re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", string)
        return string.lower()


def _requested_file_limit(file_ids: List[str]) -> int:
    # Keep the recent-file default, but include a complete ten-photo channel album.
    return min(10, max(9, len(file_ids)))


class FileChatTool:
    _document_texts: Mapping[str, str] = MappingProxyType({})

    def __init__(self, uid: str, chat_session_id: str) -> None:
        self.uid = uid
        self.chat_session_id = chat_session_id

        # Load chat session from database
        session_data = chat_db.get_chat_session_by_id(uid, chat_session_id)
        if not session_data:
            raise ValueError(f"Chat session {chat_session_id} not found for user {uid}")

        self.chat_session = ChatSession(**session_data)

    @staticmethod
    def upload(file_path: Union[str, Path], file_name: Optional[str] = None) -> Dict[str, Any]:
        # OpenAI Files upload/download stays direct by design: it is the file
        # bytes/file_id lifecycle, not a model call; only the completions hop
        # is gateway-metered.
        result: Dict[str, Any] = {}
        file = File(file_path)
        file.get_mime_type()

        if file.is_image():
            try:
                file.generate_thumbnail()
            except UnidentifiedImageError as error:
                # An image mime type Pillow has no decoder for (.heic from an iPhone camera roll).
                raise _unsupported_chat_file_error(file_path) from error
            file.purpose = "vision"
        elif file.is_document():
            file.purpose = "user_data"
            if not _is_pdf(str(file_path), file.mime_type):
                try:
                    result["document_text"] = read_document_text(Path(file_path))
                except UnreadableDocumentError:
                    # Accepted all the same: released apps show no reason for a refused upload,
                    # but they do show the chat reply that explains it (unreadable_reply).
                    result["document_text"] = ''
        else:
            # Reject anything else at attach, never after the user sends the chat.
            raise _unsupported_chat_file_error(file_path)

        with open(file_path, 'rb') as f:
            # upload file to OpenAI
            try:
                # file_path is a randomized temp name on the upload routes; send the
                # provider the name the user picked so it is what lands on the chat
                # record, not the temp basename the provider would echo back.
                upload_file = (Path(file_name).name, f) if file_name else f
                response = openai.files.create(file=upload_file, purpose=cast(Any, file.purpose))
            except openai.BadRequestError as error:
                # The provider rejects the extension (audio/video, archives it does not index).
                raise _unsupported_chat_file_error(file_path) from error
            if response:
                file.file_id = response.id
                file.file_name = response.filename

                result["file_name"] = response.filename
                result["file_id"] = response.id
                result["mime_type"] = file.mime_type
                if file.is_image():
                    result["thumbnail"] = file.thumbnail_path
                    result["thumbnail_name"] = file.thumbnail_name
        return result

    @staticmethod
    def _write_poster(strip: Any, thumbnail_path: Path, size: Tuple[int, int] = (256, 256)) -> None:
        """Make a video's chat thumbnail its opening frame, not a shrunken overview grid.

        The filmstrip's first cell is the earliest sampled frame. On any failure the
        overview-grid thumbnail already on disk stays.
        """
        try:
            with Image.open(BytesIO(strip.jpeg)) as grid:
                frame = grid.crop((0, 0, strip.cell_width, strip.cell_height))
                frame.thumbnail(size)
                frame.convert('RGB').save(thumbnail_path, format='JPEG', quality=80)
        except Exception:
            logger.warning('video poster thumbnail failed; keeping the overview thumbnail')

    @staticmethod
    def upload_video(
        directory: Union[str, Path], file_name: str, digest: Any, transcript: str, uid: str
    ) -> Dict[str, Any]:
        """Store a video as its overview sheet (the chat file) plus its filmstrip.

        ``digest`` is a utils.media.video_frames.VideoDigest. Returns FileChatTool.upload's
        result with a ``video`` dict ready for FileChat(video=...).
        """
        # The user's name is only a display name; the file on disk has a fixed name.
        stem = re.sub(r'[^\w .-]', '_', Path(file_name).stem).strip(' .')[:100] or 'video'
        sheet_name = f'{stem}.jpg'
        # Random, like the upload routes' temp names: the thumbnail's storage name derives from it.
        sheet_path = Path(directory) / f'{uuid.uuid4().hex}.jpg'
        sheet_path.write_bytes(digest.sheet)
        result = FileChatTool.upload(sheet_path, file_name=sheet_name)
        strip = digest.strip
        if result.get('thumbnail'):
            FileChatTool._write_poster(strip, Path(result['thumbnail']))
        try:
            response = openai.files.create(file=('filmstrip.jpg', strip.jpeg), purpose=cast(Any, 'vision'))
        except Exception:
            # The overview alone still answers; a missing filmstrip only disables closer looks.
            logger.warning('video filmstrip upload failed')
            response = None
        result['video'] = ChatFileVideo(
            duration_seconds=digest.duration,
            frame_times=list(digest.sheet_times),
            strip_file_id=response.id if response else '',
            strip_times=list(strip.times),
            strip_columns=strip.columns,
            strip_cell_width=strip.cell_width,
            strip_cell_height=strip.cell_height,
            transcript=encryption.encrypt(transcript, uid) if transcript else '',
        )
        return result

    def process_chat_with_file(
        self, question: str, file_ids: List[str], video_window: Optional[Tuple[float, float]] = None
    ) -> str:
        """Process chat with file attachments (non-streaming, agentic tool path).

        ``video_window`` (seconds) swaps each video's overview sheet for denser frames from that span.
        """
        files_data = chat_db.get_chat_files_desc(self.uid, files_id=file_ids, limit=_requested_file_limit(file_ids))
        files = safe_file_chats(files_data)
        self._load_document_texts(files_data)
        return self._ask_files(question, files, video_window)

    async def process_chat_with_file_stream(
        self,
        question: str,
        file_ids: List[str],
        callback: Optional[_StreamingCallbackProtocol] = None,
    ) -> str:
        """Process chat with file attachments (streaming)."""
        # Offloaded: the Firestore read is sync and blocks the event loop in this async path.
        # If this pre-stream setup fails, signal the streaming callback's end before propagating
        # so it is not left dangling.
        assert callback is not None  # streaming path always supplies a callback
        try:
            files_data = await run_blocking(
                db_executor,
                chat_db.get_chat_files_desc,
                self.uid,
                files_id=file_ids,
                limit=_requested_file_limit(file_ids),
            )
            files = safe_file_chats(files_data)
            self._load_document_texts(files_data)
        except Exception:
            callback.end_nowait()
            raise

        return await self._ask_files_stream(question, files, callback)

    async def _ask_files_stream(
        self,
        question: str,
        files: List[FileChat],
        callback: Optional[_StreamingCallbackProtocol] = None,
    ) -> str:
        """One Chat Completions stream: images as base64 image_url, documents as file parts."""
        reply = self._reply_without_model(files)
        if reply:
            assert callback is not None
            await callback.put_data(reply)
            await callback.end()
            return reply
        if generated_compute_configured():
            await run_blocking(db_executor, require_generated_compute, self.uid, 'file_chat_vision', allow_byok=False)
        assert callback is not None
        output_list: List[str] = []
        gateway_fallback_used = False
        try:
            try:
                try:
                    messages = await self._completion_messages(question, files)
                    gateway_enabled = _file_chat_gateway_enabled()
                    model = _completion_model(files)
                    if gateway_enabled:
                        # Gateway lanes accept max_completion_tokens on every model
                        # and stay in the ledger; typed SDK errors keep their meaning.
                        try:
                            stream = await get_file_chat_gateway_async_client().chat.completions.create(
                                model=model,
                                messages=messages,
                                stream=True,
                                max_completion_tokens=_FILE_CHAT_COMPLETION_TOKENS,
                                extra_headers=file_chat_feature_header(model, uid=self.uid),
                            )
                        except openai.NotFoundError as error:
                            if not is_gateway_model_not_found(error):
                                raise
                            gateway_fallback_used = True
                            model = _direct_completion_model(files)
                            stream = await _get_async_openai().chat.completions.create(
                                model=model,
                                messages=messages,
                                stream=True,
                                max_completion_tokens=_FILE_CHAT_COMPLETION_TOKENS,
                            )
                    else:
                        model = _direct_completion_model(files)
                        stream = await _get_async_openai().chat.completions.create(
                            model=model,
                            messages=messages,
                            stream=True,
                            max_completion_tokens=_FILE_CHAT_COMPLETION_TOKENS,
                        )
                except (openai.NotFoundError, openai.BadRequestError) as error:
                    _reraise_provider_file_error(error)
                async for chunk in stream:
                    delta = chunk.choices[0].delta if chunk.choices else None
                    if delta and delta.content:
                        await callback.put_data(delta.content)
                        output_list.append(delta.content)
            finally:
                await callback.end()
        except Exception:
            if gateway_fallback_used:
                _record_gateway_file_chat_fallback('exhausted')
            raise
        if gateway_fallback_used:
            _record_gateway_file_chat_fallback('recovered')
        return ''.join(output_list)

    def _ask_files(
        self, question: str, files: List[FileChat], video_window: Optional[Tuple[float, float]] = None
    ) -> str:
        """Non-streaming Chat Completions path used by search_files_tool."""
        reply = self._reply_without_model(files)
        if reply:
            return reply
        require_generated_compute(self.uid, 'file_chat_documents', allow_byok=False)
        gateway_fallback_used = False
        try:
            try:
                messages = self._completion_messages_sync(question, files, video_window)
                gateway_enabled = _file_chat_gateway_enabled()
                model = _completion_model(files)
                if gateway_enabled:
                    try:
                        response = get_file_chat_gateway_sync_client().chat.completions.create(
                            model=model,
                            messages=messages,
                            max_completion_tokens=_FILE_CHAT_COMPLETION_TOKENS,
                            extra_headers=file_chat_feature_header(model, uid=self.uid),
                        )
                    except openai.NotFoundError as error:
                        if not is_gateway_model_not_found(error):
                            raise
                        gateway_fallback_used = True
                        model = _direct_completion_model(files)
                        response = _get_sync_openai().chat.completions.create(
                            model=model,
                            messages=messages,
                            max_completion_tokens=_FILE_CHAT_COMPLETION_TOKENS,
                        )
                else:
                    model = _direct_completion_model(files)
                    response = _get_sync_openai().chat.completions.create(
                        model=model,
                        messages=messages,
                        max_completion_tokens=_FILE_CHAT_COMPLETION_TOKENS,
                    )
            except (openai.NotFoundError, openai.BadRequestError) as error:
                _reraise_provider_file_error(error)
            choice = response.choices[0] if response.choices else None
            content = choice.message.content if choice and choice.message else None
            if not content:
                raise ProviderRejectedChatFileError("The file could not be processed.")
        except Exception:
            if gateway_fallback_used:
                _record_gateway_file_chat_fallback('exhausted')
            raise
        if gateway_fallback_used:
            _record_gateway_file_chat_fallback('recovered')
        return content

    def _load_document_texts(self, files_data: List[Dict[str, Any]]) -> None:
        self._document_texts = share_question_text(
            {
                row['id']: encryption.decrypt(row['document_text'], self.uid) if row['document_text'] else ''
                for row in files_data
                if row.get('id') and row.get('document_text') is not None
            }
        )

    def _unreadable_reply(self, file: FileChat) -> Optional[str]:
        """Why this attachment cannot be read, or None when it can."""
        if file.is_image() or not file.is_document() or _is_pdf(file.name, file.mime_type):
            return None
        text = self._document_texts.get(file.id)
        if text is None:
            return "I can't open this file any more. Please attach it again."  # uploaded before the text was kept
        return None if text else unreadable_reply(file.name)

    def _reply_without_model(self, files: List[FileChat]) -> Optional[str]:
        """The whole answer when not one attachment can be read; None when the model has something to read."""
        replies = [self._unreadable_reply(file) for file in files]
        if not replies or None in replies:
            return None
        return ' '.join(dict.fromkeys(reply for reply in replies if reply))

    def _document_part(self, file: FileChat) -> ChatCompletionContentPartParam:
        if _is_pdf(file.name, file.mime_type):
            return cast(ChatCompletionContentPartParam, {"type": "file", "file": {"file_id": file.openai_file_id}})
        reply = self._unreadable_reply(file)
        if reply:
            # Say so instead of sending a part the provider refuses, which would also lose the
            # answer about the other files.
            return {"type": "text", "text": f"Attachment {file.name} cannot be read. Tell the user: {reply}"}
        return {"type": "text", "text": f"Attachment {file.name}, its content:\n{self._document_texts[file.id]}"}

    async def _completion_messages(self, question: str, files: List[FileChat]) -> List[ChatCompletionMessageParam]:
        contents: List[ChatCompletionContentPartParam] = [{"type": "text", "text": question}]
        openai_client = _get_async_openai()
        for file in files:
            if file.is_image():
                try:
                    file_content = await openai_client.files.content(file.openai_file_id)
                    raw = file_content.read()
                except (openai.NotFoundError, openai.BadRequestError) as error:
                    _reraise_provider_file_error(error)
                if file.video:
                    contents.append({"type": "text", "text": self._video_note(file, file.video.frame_times)})
                b64 = base64.b64encode(raw).decode('utf-8')
                mime = file.mime_type or 'image/png'
                contents.append(
                    cast(
                        ChatCompletionContentPartParam,
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{mime};base64,{b64}", "detail": "auto"},
                        },
                    )
                )
            elif file.is_document():
                contents.append(self._document_part(file))
            else:
                raise UnsupportedChatFileError(
                    f"Unsupported attachment: '{Path(file.name).suffix.lstrip('.').lower() or 'this'}' "
                    "files are not supported in chat."
                )
        return [cast(ChatCompletionMessageParam, {"role": "user", "content": contents})]

    def _completion_messages_sync(
        self, question: str, files: List[FileChat], video_window: Optional[Tuple[float, float]] = None
    ) -> List[ChatCompletionMessageParam]:
        contents: List[ChatCompletionContentPartParam] = [{"type": "text", "text": question}]
        for file in files:
            if file.is_image():
                windowed = bool(file.video and video_window and file.video.strip_file_id)
                try:
                    source = file.video.strip_file_id if windowed and file.video else file.openai_file_id
                    file_content = openai.files.content(source)
                    raw = file_content.read()
                except (openai.NotFoundError, openai.BadRequestError) as error:
                    _reraise_provider_file_error(error)
                mime = file.mime_type or 'image/png'
                if file.video:
                    times: Sequence[float] = file.video.frame_times
                    if windowed and video_window:
                        raw, times = self._video_window(file.video, raw, video_window)
                        mime = 'image/jpeg'
                    contents.append(
                        {"type": "text", "text": self._video_note(file, times, video_window if windowed else None)}
                    )
                b64 = base64.b64encode(raw).decode('utf-8')
                contents.append(
                    cast(
                        ChatCompletionContentPartParam,
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{mime};base64,{b64}", "detail": "auto"},
                        },
                    )
                )
            elif file.is_document():
                contents.append(self._document_part(file))
            else:
                raise UnsupportedChatFileError(
                    f"Unsupported attachment: '{Path(file.name).suffix.lstrip('.').lower() or 'this'}' "
                    "files are not supported in chat."
                )
        return [cast(ChatCompletionMessageParam, {"role": "user", "content": contents})]

    def _video_note(self, file: FileChat, times: Sequence[float], window: Optional[Tuple[float, float]] = None) -> str:
        from utils.media.video_frames import describe

        assert file.video is not None
        transcript = encryption.decrypt(file.video.transcript, self.uid) if file.video.transcript else ''
        span = f' Frames from {window[0]:g}-{window[1]:g} s.' if window else ''
        return f'Attachment {file.name}:{span} ' + describe(
            file.video.duration_seconds, times, transcript, tool_hint=False
        )

    @staticmethod
    def _video_window(video: ChatFileVideo, strip: bytes, window: Tuple[float, float]) -> Tuple[bytes, Sequence[float]]:
        from utils.media.video_frames import window_sheet

        return window_sheet(
            strip,
            video.strip_times,
            video.strip_columns,
            video.strip_cell_width,
            video.strip_cell_height,
            window[0],
            window[1],
        )

    @staticmethod
    def cleanup(
        file_ids: Sequence[str], budget_seconds: float = math.inf, keep_claim: Callable[[], None] | None = None
    ) -> List[str]:
        """Delete files at OpenAI and return the ids still there. A file it no longer has counts as deleted.

        A refusal is about one file. Any other failure (no key, no connection, an outage)
        would meet every file, so the rest wait for the next attempt instead of timing out in turn.
        So do the files not reached within ``budget_seconds``.
        """
        left: List[str] = []
        started_at = renewed_at = time.monotonic()
        for position, file_id in enumerate(file_ids):
            now = time.monotonic()
            if now - started_at >= budget_seconds:
                return left + list(file_ids[position:])
            if keep_claim is not None and now - renewed_at >= _CLAIM_RENEW_SECONDS:
                keep_claim()
                renewed_at = now
            try:
                openai.files.delete(file_id, timeout=30.0)
            except openai.NotFoundError:
                continue
            except Exception as error:
                left.append(file_id)
                logger.error(
                    'file chat file deletion failed error_type=%s provider_key=%s',
                    type(error).__name__,
                    # The client raises the bare base class only when it has no key.
                    'missing' if type(error) is openai.OpenAIError else 'set',
                )
                if not isinstance(error, (openai.BadRequestError, openai.PermissionDeniedError)):
                    return left + list(file_ids[position + 1 :])
        return left
