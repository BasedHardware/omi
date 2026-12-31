"""Behavioral coverage for Assistants sunset → Chat Completions file chat.

SCA-362 / SCA-361: non-vision file chat must not touch beta.threads / beta.assistants,
and provider 4xx must become a single typed error frame (no canned second answer).
"""

import logging
import os
from datetime import datetime, timezone
from types import SimpleNamespace
import httpx
import openai
import pytest

os.environ.setdefault('OPENAI_API_KEY', 'sk-test-not-real')
os.environ.setdefault(
    'ENCRYPTION_SECRET',
    'omi_ZwB2ZNqB2HHpMK6wStk7sTpavJiPTFg7gXUHnc4tFABPU6pZ2c2DKgehtfgi4RZv',
)

from models.chat import FileChat  # noqa: E402
from utils.media.document_text import CUT_NOTE, MAX_QUESTION_TEXT_BYTES  # noqa: E402
from utils.other import chat_file  # noqa: E402
from utils.retrieval import graph  # noqa: E402
from utils.retrieval.agentic import AGENT_STREAM_FAILURE_MESSAGE  # noqa: E402
import utils.retrieval.tools.file_tools as file_tools  # noqa: E402
from utils.llm.model_config import LUNA_MODEL


class _Callback:
    def __init__(self) -> None:
        self.chunks: list[str] = []
        self.ended = False

    async def put_data(self, text: str) -> None:
        self.chunks.append(text)

    async def end(self) -> None:
        self.ended = True

    def end_nowait(self) -> None:
        self.ended = True


class _AsyncStream:
    def __init__(self, chunks: list[object]) -> None:
        self._chunks = iter(chunks)

    def __aiter__(self):
        return self

    async def __anext__(self):
        try:
            return next(self._chunks)
        except StopIteration as error:
            raise StopAsyncIteration from error


class _ForbiddenAssistants:
    def __getattr__(self, name: str):
        raise AssertionError(f'Assistants API {name} must not be called')


def _pdf_file() -> FileChat:
    return FileChat(
        id='file-1',
        name='note.pdf',
        mime_type='application/pdf',
        openai_file_id='openai-file-1',
        created_at=datetime.now(timezone.utc),
    )


def _token(text: str) -> SimpleNamespace:
    return SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content=text))])


def _not_found() -> openai.NotFoundError:
    return openai.NotFoundError(
        message='Error code: 404 - No such File object',
        response=SimpleNamespace(request=None, status_code=404, headers={}),
        body={'error': {'param': 'file_id', 'message': 'No such File object'}},
    )


@pytest.mark.asyncio
async def test_doc_file_chat_uses_completions_and_never_assistants(monkeypatch):
    request: dict[str, object] = {}

    async def create_completion(**kwargs):
        request.update(kwargs)
        return _AsyncStream([_token('PDF summary')])

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create_completion)))
    monkeypatch.setattr(chat_file, '_get_async_openai', lambda: client)
    monkeypatch.setattr(chat_file.openai, 'beta', _ForbiddenAssistants())
    monkeypatch.setattr(
        chat_file.chat_db,
        'get_chat_files_desc',
        lambda *_args, **_kwargs: [_pdf_file().model_dump()],
    )
    tool = object.__new__(chat_file.FileChatTool)
    tool.uid = 'user-1'
    tool.chat_session_id = 'session-1'
    callback = _Callback()

    answer = await tool.process_chat_with_file_stream('summarize', ['file-1'], callback)

    assert answer == 'PDF summary'
    assert callback.chunks == ['PDF summary']
    assert callback.ended is True
    assert request['model'] == LUNA_MODEL
    assert request['max_completion_tokens'] == 2048
    assert 'max_tokens' not in request
    assert request['messages'][0]['content'][1] == {'type': 'file', 'file': {'file_id': 'openai-file-1'}}
    assert getattr(tool, 'thread_id', None) is None
    assert getattr(tool, 'assistant_id', None) is None
    assert not hasattr(chat_file.chat_db, 'update_chat_session_openai_ids')


def test_upload_pdf_uses_user_data_and_rejects_unsupported(tmp_path, monkeypatch):
    created: dict[str, object] = {}

    def _create(*, file, purpose):
        created['purpose'] = purpose
        return SimpleNamespace(id='file-1', filename='note.pdf')

    monkeypatch.setattr(chat_file.openai, 'files', SimpleNamespace(create=_create))

    pdf_path = tmp_path / 'note.pdf'
    pdf_path.write_bytes(b'%PDF-1.1\n%%EOF\n')
    result = chat_file.FileChatTool.upload(pdf_path)
    assert result['file_id'] == 'file-1'
    assert created['purpose'] == 'user_data'

    zip_path = tmp_path / 'archive.zip'
    zip_path.write_bytes(b'PK\x03\x04')
    with pytest.raises(chat_file.UnsupportedChatFileError, match='zip'):
        chat_file.FileChatTool.upload(zip_path)


def _stored_row(name: str, mime_type: str, text: str | None) -> dict:
    file = FileChat(
        id=name,
        name=name,
        mime_type=mime_type,
        openai_file_id=f'openai-{name}',
        created_at=datetime.now(timezone.utc),
    )
    return chat_file.stored_file_row(file, {'document_text': text}, 'user-1')


def _asked_content(monkeypatch, rows: list[dict]) -> list[dict]:
    """The content parts the provider receives for a question about these stored files."""
    request: dict[str, object] = {}

    def create_completion(**kwargs):
        request.update(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content='answer'))])

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create_completion)))
    monkeypatch.setattr(chat_file, '_get_sync_openai', lambda: client)
    monkeypatch.setattr(chat_file, 'require_generated_compute', lambda *_args, **_kwargs: None)
    monkeypatch.setattr(chat_file.chat_db, 'get_chat_files_desc', lambda *_args, **_kwargs: rows)
    tool = object.__new__(chat_file.FileChatTool)
    tool.uid = 'user-1'
    assert tool.process_chat_with_file('What is the code word?', [row['id'] for row in rows]) == 'answer'
    return request['messages'][0]['content']


def test_only_a_pdf_is_sent_as_a_file_part(monkeypatch):
    """Chat Completions answers 400 to a file part of any other type (probe 2026-12-25)."""
    docx = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    content = _asked_content(
        monkeypatch,
        [
            _stored_row('note.txt', 'text/plain', 'The code word is tangerine.'),
            _stored_row('brief.docx', docx, 'A brief.'),
            _stored_row('scan.pdf', 'application/pdf', None),
        ],
    )

    assert content[1:] == [
        {'type': 'text', 'text': 'Attachment note.txt, its content:\nThe code word is tangerine.'},
        {'type': 'text', 'text': 'Attachment brief.docx, its content:\nA brief.'},
        {'type': 'file', 'file': {'file_id': 'openai-scan.pdf'}},
    ]


def test_document_uploaded_before_the_fix_does_not_lose_the_other_files(monkeypatch):
    content = _asked_content(
        monkeypatch,
        [_stored_row('old.txt', 'text/plain', None), _stored_row('scan.pdf', 'application/pdf', None)],
    )

    assert content[1] == {
        'type': 'text',
        'text': "Attachment old.txt cannot be read. Tell the user: I can't open this file any more. "
        'Please attach it again.',
    }
    assert content[2] == {'type': 'file', 'file': {'file_id': 'openai-scan.pdf'}}


TYPE_REPLY = "I can't read this type of file yet. Try a PDF or a plain text file."
NO_TEXT_REPLY = "I couldn't find any text in this file. Try sending it as a PDF or a photo."


@pytest.mark.parametrize(
    'names,reply',
    [
        (['letter.doc'], TYPE_REPLY),
        (['old.xls', 'old.ppt'], TYPE_REPLY),
        (['empty.txt'], NO_TEXT_REPLY),
        (['pictures-only.docx'], NO_TEXT_REPLY),
        (['letter.doc', 'empty.txt'], f'{TYPE_REPLY} {NO_TEXT_REPLY}'),
    ],
)
def test_a_question_about_only_unreadable_files_gets_a_plain_reply_without_the_model(monkeypatch, names, reply):
    rows = [_stored_row(name, 'application/octet-stream', '') for name in names]
    monkeypatch.setattr(chat_file, 'require_generated_compute', _must_not_run)
    monkeypatch.setattr(chat_file, '_get_sync_openai', _must_not_run)
    monkeypatch.setattr(chat_file.chat_db, 'get_chat_files_desc', lambda *_args, **_kwargs: rows)

    assert _tool().process_chat_with_file('What does it say?', names) == reply


@pytest.mark.asyncio
async def test_the_plain_reply_is_streamed_too(monkeypatch):
    rows = [_stored_row('letter.doc', 'application/msword', '')]
    monkeypatch.setattr(chat_file, '_get_async_openai', _must_not_run)
    monkeypatch.setattr(chat_file.chat_db, 'get_chat_files_desc', lambda *_args, **_kwargs: rows)
    callback = _Callback()

    assert await _tool().process_chat_with_file_stream('What does it say?', ['letter.doc'], callback) == TYPE_REPLY
    assert (callback.chunks, callback.ended) == ([TYPE_REPLY], True)


def test_an_unreadable_file_beside_a_readable_one_keeps_the_answer_and_the_explanation(monkeypatch):
    content = _asked_content(
        monkeypatch,
        [
            _stored_row('letter.doc', 'application/msword', ''),
            _stored_row('note.txt', 'text/plain', 'The code word is tangerine.'),
        ],
    )

    assert content[1]['text'] == f'Attachment letter.doc cannot be read. Tell the user: {TYPE_REPLY}'
    assert content[2]['text'].endswith('The code word is tangerine.')


def test_several_long_documents_fit_one_question(monkeypatch):
    long = 'a long line of text\n' * 15_000  # 300,000 bytes, the most one file keeps
    names = [f'long-{number}.txt' for number in range(5)]

    content = _asked_content(monkeypatch, [_stored_row(name, 'text/plain', long) for name in names])

    documents = [part['text'] for part in content[1:]]
    assert len(documents) == 5
    assert all(text.endswith(CUT_NOTE) for text in documents)
    assert sum(len(text.encode()) for text in documents) < MAX_QUESTION_TEXT_BYTES + 1_000


@pytest.mark.parametrize('status', [200, 400, 500])
def test_document_text_never_reaches_the_logs(monkeypatch, caplog, capfd, tmp_path, status):
    """Upload, question, provider failure and removal, through the real provider client."""
    secret = 'tangerine-7719'

    def provider(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith('/files'):
            return httpx.Response(200, json={'id': 'file-x', 'filename': 'note.txt', 'object': 'file'})
        assert secret in request.read().decode()  # the model does get the text
        if status != 200:
            return httpx.Response(status, json={'error': {'message': 'refused', 'param': 'messages', 'code': None}})
        message = {'role': 'assistant', 'content': 'answer'}
        return httpx.Response(200, json={'id': 'c', 'choices': [{'index': 0, 'message': message}]})

    transport = httpx.MockTransport(provider)
    client = openai.OpenAI(api_key='sk-test', max_retries=0, http_client=httpx.Client(transport=transport))
    monkeypatch.setattr(chat_file.openai, 'files', client.files)
    monkeypatch.setattr(chat_file, '_get_sync_openai', lambda: client)
    monkeypatch.setattr(chat_file, 'require_generated_compute', lambda *_args, **_kwargs: None)
    session = {'id': 's1', 'created_at': datetime.now(timezone.utc), 'file_ids': ['note']}
    monkeypatch.setattr(chat_file.chat_db, 'get_chat_session_by_id', lambda *_args: session)
    path = tmp_path / 'note.txt'
    path.write_text(f'The code word is {secret}.')

    with caplog.at_level(logging.INFO):  # production's level
        uploaded = chat_file.FileChatTool.upload(path, file_name='note.txt')
        file = FileChat(
            id='note',
            name='note.txt',
            mime_type='text/plain',
            openai_file_id='file-x',
            created_at=datetime.now(timezone.utc),
        )
        row = chat_file.stored_file_row(file, uploaded, 'u1')
        malformed = {**row, 'mime_type': None}
        monkeypatch.setattr(chat_file.chat_db, 'get_chat_files_desc', lambda *_args, **_kwargs: [row, malformed])
        answer = file_tools.search_files_tool.func(
            question='What is the code word?', config={'configurable': {'user_id': 'u1', 'chat_session_id': 's1'}}
        )

    assert (answer == 'answer') is (status == 200)
    assert caplog.records
    output = capfd.readouterr()
    assert secret not in caplog.text + answer + output.out + output.err
    assert row['document_text'] not in caplog.text + output.out + output.err


def _cleanup_with_hold(monkeypatch, hold) -> tuple[list, list]:
    """What removing a chat's files deletes at the provider and in Firestore."""
    session = {'id': 's1', 'created_at': datetime.now(timezone.utc), 'file_ids': ['note.txt']}
    provider: list = []
    rows: list = []
    monkeypatch.setattr(chat_file.chat_db, 'get_chat_session_by_id', lambda *_args: session)
    monkeypatch.setattr(chat_file.chat_db, 'get_shared_file_ids', lambda *_args: set())
    monkeypatch.setattr(
        chat_file.chat_db, 'get_chat_files', lambda *_args: [_stored_row('note.txt', 'text/plain', 'text')]
    )
    monkeypatch.setattr(chat_file.chat_db, 'delete_multi_files', lambda _uid, files: rows.extend(files))
    monkeypatch.setattr(chat_file.chat_db, 'remove_file_text', lambda *_args: None)
    monkeypatch.setattr(chat_file.chat_db, 'remove_files_from_chat_session', lambda *_args: None)
    monkeypatch.setattr(
        chat_file.openai, 'files', SimpleNamespace(delete=lambda file_id, **_kwargs: provider.append(file_id))
    )
    monkeypatch.setattr(chat_file.legal_holds, 'assert_account_deletion_permitted', hold)
    chat_file.delete_session_files('user-1', 's1')
    return provider, [row['id'] for row in rows]


def test_removing_a_chat_removes_its_files_unless_the_account_is_held(monkeypatch):
    def held(_uid):
        raise chat_file.legal_holds.LegalHoldActive('held')

    assert _cleanup_with_hold(monkeypatch, held) == ([], [])
    assert _cleanup_with_hold(monkeypatch, lambda _uid: None) == (['openai-note.txt'], ['note.txt'])


def test_an_unreadable_hold_stops_the_removal_so_it_can_be_retried(monkeypatch):
    def unavailable(_uid):
        raise chat_file.legal_holds.LegalHoldAuthorityUnavailable('down')

    with pytest.raises(chat_file.legal_holds.LegalHoldAuthorityUnavailable):
        _cleanup_with_hold(monkeypatch, unavailable)


def _must_not_run(*_args, **_kwargs):
    raise AssertionError('no model call is needed to say a file cannot be read')


def _tool() -> chat_file.FileChatTool:
    tool = object.__new__(chat_file.FileChatTool)
    tool.uid = 'user-1'
    return tool


def test_document_text_is_encrypted_and_never_part_of_the_file_model():
    row = _stored_row('note.txt', 'text/plain', 'The code word is tangerine.')

    assert 'tangerine' not in row['document_text']
    assert 'document_text' not in chat_file.safe_file_chats([row])[0].client_dump()


def test_completion_messages_reject_legacy_unsupported_type():
    tool = object.__new__(chat_file.FileChatTool)
    attached = FileChat(
        id='file-1',
        name='note.ogg',
        mime_type='audio/ogg',
        openai_file_id='openai-file-ogg',
        created_at=datetime.now(timezone.utc),
    )
    with pytest.raises(chat_file.UnsupportedChatFileError, match='ogg'):
        tool._completion_messages_sync('summarize', [attached])


def test_search_files_tool_provider_failure_is_soft(monkeypatch):
    session = {
        'id': 's1',
        'created_at': datetime.now(timezone.utc),
        'file_ids': ['f1'],
    }
    monkeypatch.setattr(file_tools.chat_db, 'get_chat_session_by_id', lambda *_args: session)

    class _Boom:
        def __init__(self, *_args, **_kwargs):
            pass

        def process_chat_with_file(self, *_args, **_kwargs):
            raise RuntimeError('failed to create OpenAI thread')

    monkeypatch.setattr(file_tools, 'FileChatTool', _Boom)

    result = file_tools.search_files_tool.func(
        question='what does this say?',
        config={'configurable': {'user_id': 'u1', 'chat_session_id': 's1'}},
    )
    assert isinstance(result, str)
    assert result.startswith('I encountered an error while searching the files')


def test_search_files_tool_provider_rejection_is_not_a_server_error(monkeypatch, caplog):
    session = {
        'id': 's1',
        'created_at': datetime.now(timezone.utc),
        'file_ids': ['f1'],
    }
    monkeypatch.setattr(file_tools.chat_db, 'get_chat_session_by_id', lambda *_args: session)

    class _Rejected:
        def __init__(self, *_args, **_kwargs):
            pass

        def process_chat_with_file(self, *_args, **_kwargs):
            raise chat_file.ProviderRejectedChatFileError('The file could not be processed.')

    monkeypatch.setattr(file_tools, 'FileChatTool', _Rejected)

    with caplog.at_level(logging.DEBUG, logger='utils.retrieval.tools.file_tools'):
        result = file_tools.search_files_tool.func(
            question='what does this say?',
            config={'configurable': {'user_id': 'u1', 'chat_session_id': 's1'}},
        )

    assert result == 'The file could not be processed.'
    assert not any(record.levelno >= logging.ERROR for record in caplog.records)
    assert any(
        record.levelno == logging.WARNING and 'provider rejected the file' in record.getMessage()
        for record in caplog.records
    )
    assert all(record.exc_info in (None, (None, None, None)) for record in caplog.records)


def _bad_request_error(body: object) -> openai.BadRequestError:
    return openai.BadRequestError(
        message='Error code: 400 - rejected',
        response=SimpleNamespace(request=None, status_code=400, headers={}),
        body=body,
    )


def _run_search_files_tool_rejection(monkeypatch, caplog, error: Exception):
    session = {
        'id': 's1',
        'created_at': datetime.now(timezone.utc),
        'file_ids': ['f1'],
    }
    monkeypatch.setattr(file_tools.chat_db, 'get_chat_session_by_id', lambda *_args: session)

    class _Rejected:
        def __init__(self, *_args, **_kwargs):
            pass

        def process_chat_with_file(self, *_args, **_kwargs):
            raise chat_file.ProviderRejectedChatFileError('The file could not be processed.') from error

    monkeypatch.setattr(file_tools, 'FileChatTool', _Rejected)
    with caplog.at_level(logging.DEBUG, logger='utils.retrieval.tools.file_tools'):
        return file_tools.search_files_tool.func(
            question='what does this say?',
            config={'configurable': {'user_id': 'u1', 'chat_session_id': 's1'}},
        )


def test_search_files_tool_request_shape_400_stays_a_server_error(monkeypatch, caplog):
    # A 400 naming a field our request constructs (bad model id, unsupported
    # token budget) is a deployment fault: it must stay error-level with the
    # traceback instead of masquerading as a rejected user file.
    cause = _bad_request_error({'error': {'param': 'model', 'message': "Invalid 'model'"}})

    result = _run_search_files_tool_rejection(monkeypatch, caplog, cause)

    assert result == 'I encountered an error while searching the files. Please try again or rephrase your question.'
    error_records = [record for record in caplog.records if record.levelno >= logging.ERROR]
    assert error_records, 'request-shape 400 must be reported at ERROR'
    assert any(record.exc_info for record in error_records), 'traceback must be preserved'
    assert not any(
        record.levelno == logging.WARNING and 'provider rejected the file' in record.getMessage()
        for record in caplog.records
    )


def test_search_files_tool_attachment_shaped_400_stays_soft(monkeypatch, caplog):
    # A 400 whose param points at the attachment itself (stale file id inside
    # the message content) is unreadable user input, not a deployment fault.
    cause = _bad_request_error(
        {'error': {'param': 'messages[0].content[1].file.file_id', 'message': 'No such File object'}}
    )

    result = _run_search_files_tool_rejection(monkeypatch, caplog, cause)

    assert result == 'The file could not be processed.'
    assert not any(record.levelno >= logging.ERROR for record in caplog.records)
    assert any(
        record.levelno == logging.WARNING and 'provider rejected the file' in record.getMessage()
        for record in caplog.records
    )


def test_search_files_tool_gateway_request_shape_400_stays_a_server_error(monkeypatch, caplog):
    # Gateway-normalized 400: the gateway collapses every provider rejection to
    # param='provider' code='provider_request_rejected' but now serializes its
    # bounded provider_rejection classifier. A request-shape member must stay
    # error-level; the attachment-shaped members must not match it.
    cause = _bad_request_error(
        {
            'error': {
                'param': 'provider',
                'code': 'provider_request_rejected',
                'provider_rejection': 'invalid_model',
            }
        }
    )

    result = _run_search_files_tool_rejection(monkeypatch, caplog, cause)

    assert result == 'I encountered an error while searching the files. Please try again or rephrase your question.'
    error_records = [record for record in caplog.records if record.levelno >= logging.ERROR]
    assert error_records, 'gateway request-shape 400 must be reported at ERROR'
    assert any(record.exc_info for record in error_records), 'traceback must be preserved'


def test_search_files_tool_gateway_attachment_rejection_stays_soft(monkeypatch, caplog):
    # Gateway-normalized 400 whose bounded classifier is not request-shaped
    # (e.g. context_length_exceeded from a huge attachment) stays soft.
    cause = _bad_request_error(
        {
            'error': {
                'param': 'provider',
                'code': 'provider_request_rejected',
                'provider_rejection': 'context_length_exceeded',
            }
        }
    )

    result = _run_search_files_tool_rejection(monkeypatch, caplog, cause)

    assert result == 'The file could not be processed.'
    assert not any(record.levelno >= logging.ERROR for record in caplog.records)
    assert any(
        record.levelno == logging.WARNING and 'provider rejected the file' in record.getMessage()
        for record in caplog.records
    )


def test_search_files_tool_gateway_nested_attachment_rejection_stays_soft(monkeypatch, caplog):
    # The gateway preserves a bounded attachment-specific classification for
    # nested attachment params (messages[...]....file.file_id): an unreadable
    # user file must stay soft, not collapse into invalid_messages.
    cause = _bad_request_error(
        {
            'error': {
                'param': 'provider',
                'code': 'provider_request_rejected',
                'provider_rejection': 'invalid_attachment',
            }
        }
    )

    result = _run_search_files_tool_rejection(monkeypatch, caplog, cause)

    assert result == 'The file could not be processed.'
    assert not any(record.levelno >= logging.ERROR for record in caplog.records)
    assert any(
        record.levelno == logging.WARNING and 'provider rejected the file' in record.getMessage()
        for record in caplog.records
    )


def test_search_files_tool_gateway_injected_option_rejection_stays_a_server_error(monkeypatch, caplog):
    # The gateway injects reasoning_effort on the file-chat lanes; a provider
    # rejecting that option is a gateway-config fault and stays error-level.
    cause = _bad_request_error(
        {
            'error': {
                'param': 'provider',
                'code': 'provider_request_rejected',
                'provider_rejection': 'unsupported_reasoning_effort',
            }
        }
    )

    result = _run_search_files_tool_rejection(monkeypatch, caplog, cause)

    assert result == 'I encountered an error while searching the files. Please try again or rephrase your question.'
    error_records = [record for record in caplog.records if record.levelno >= logging.ERROR]
    assert error_records, 'gateway-injected option rejection must be reported at ERROR'
    assert any(record.exc_info for record in error_records), 'traceback must be preserved'
