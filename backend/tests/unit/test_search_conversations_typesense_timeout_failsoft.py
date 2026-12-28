import os

os.environ.setdefault('TYPESENSE_API_KEY', 'test-key')
os.environ.setdefault('TYPESENSE_HOST', 'localhost')
os.environ.setdefault('TYPESENSE_HOST_PORT', '8108')

from unittest.mock import patch

import pytest
from typesense.api_call import ApiCall
from urllib3.exceptions import MaxRetryError, NewConnectionError, ReadTimeoutError

from utils.conversations import search as conversation_search
from utils.conversations.search import ConversationSearchUnavailableError, search_conversations
from utils.other.list_budget import ListReadBudgetExhausted
from utils.retrieval.lexical_recall import PLAIN_SEARCH_CUTOFF_MS


def test_search_conversations_typesense_timeout_failsoft():
    with patch('utils.conversations.search.client') as mock_client:
        mock_client.collections['conversations'].documents.search.side_effect = TimeoutError(
            'HTTPSConnectionPool(host="typesense"): Read timed out (read timeout=2)'
        )
        with pytest.raises(ConversationSearchUnavailableError):
            search_conversations(uid='uid-1', query='meeting notes')


def test_search_conversations_typesense_service_unavailable_failsoft():
    class ServiceUnavailable(Exception):
        pass

    ServiceUnavailable.__module__ = 'typesense.exceptions'
    with patch('utils.conversations.search.client') as mock_client:
        mock_client.collections['conversations'].documents.search.side_effect = ServiceUnavailable(
            '{"message":"not ready"}'
        )
        with pytest.raises(ConversationSearchUnavailableError):
            search_conversations(uid='uid-1', query='meeting notes')


def test_search_conversations_non_transient_error_still_raises():
    with patch('utils.conversations.search.client') as mock_client:
        mock_client.collections['conversations'].documents.search.side_effect = ValueError('bad query shape')
        with pytest.raises(Exception, match='^Failed to search conversations$') as exc_info:
            search_conversations(uid='uid-1', query='meeting notes')
        assert str(exc_info.value) == 'Failed to search conversations'
        assert 'bad query shape' not in str(exc_info.value)


@pytest.mark.parametrize(
    'value, expected', [(None, 5), ('9', 9), ('1', 1), ('30', 30), ('0', 5), ('31', 5), ('oops', 5), ('2.5', 5)]
)
def test_typesense_timeout_is_lazily_bounded(monkeypatch, value, expected):
    import utils.conversations.search as search
    from unittest.mock import MagicMock

    monkeypatch.delenv('TYPESENSE_CONNECTION_TIMEOUT_SECONDS', raising=False)
    if value is not None:
        monkeypatch.setenv('TYPESENSE_CONNECTION_TIMEOUT_SECONDS', value)
    monkeypatch.setattr(search, '_typesense_client', None)
    constructor = MagicMock()
    monkeypatch.setattr(search.typesense, 'Client', constructor, raising=False)
    search._get_typesense_client()
    assert constructor.call_args.args[0]['connection_timeout_seconds'] == expected


def test_write_client_keeps_typesense_retry_defaults(monkeypatch):
    import utils.conversations.search as search
    from unittest.mock import MagicMock

    monkeypatch.setenv('TYPESENSE_HOST', 'localhost')
    monkeypatch.setenv('TYPESENSE_HOST_PORT', '8108')
    monkeypatch.setenv('TYPESENSE_API_KEY', 'test-key')
    monkeypatch.setattr(search, '_typesense_client', None)
    constructor = MagicMock()
    monkeypatch.setattr(search.typesense, 'Client', constructor, raising=False)

    search._get_typesense_client()

    config = constructor.call_args.args[0]
    assert 'num_retries' not in config
    assert 'retry_interval_seconds' not in config


def test_keyword_helper_can_surface_degradation(monkeypatch):
    import utils.conversations.search as search

    def unavailable(**kwargs):
        raise TimeoutError('keyword index offline')

    monkeypatch.setattr(search, 'search_conversations', unavailable)
    assert search.keyword_search_conversation_ids('uid', 'topic') == []
    with pytest.raises(ConversationSearchUnavailableError):
        search.keyword_search_conversation_ids('uid', 'topic', raise_on_error=True)


@pytest.mark.parametrize(
    'query, guarded',
    [
        ('one', False),
        ('one two', False),
        ('one two three', False),
        ('one two three four', False),
        ('  a   b   c   d   e  ', False),
        ('one two three four five six', True),
        ('  a   b\tc   d   e  f  ', True),
        ('one two three four five six seven eight', True),
        ('東京出張の日程調整下半期開発計画会議', False),
        ('', False),
        ('*', False),
    ],
)
def test_plain_search_parameters(monkeypatch: pytest.MonkeyPatch, query: str, guarded: bool):
    monkeypatch.delenv('OMI_LONG_PLAIN_SEARCH_GUARD_ENABLED', raising=False)
    with patch('utils.conversations.search.client') as client:
        search = client.collections['conversations'].documents.search
        search.return_value = {'hits': []}
        search_conversations('owner', query, include_discarded=False, start_date=100, end_date=200)
        expected = {
            'q': query.strip() or '*',
            'query_by': 'structured.overview, structured.title',
            'filter_by': 'userId:=owner && discarded:=false && created_at:>=100 && created_at:<=200',
            'sort_by': 'created_at:desc',
            'per_page': 10,
            'page': 1,
            'search_cutoff_ms': PLAIN_SEARCH_CUTOFF_MS,
        }
        if guarded:
            expected.update(num_typos=1, min_len_1typo=7, prefix=False)
        search.assert_called_once_with(expected)


@pytest.mark.parametrize('off', ['false', '0', 'off', 'no'])
def test_plain_search_kill_switch_is_read_per_call(monkeypatch: pytest.MonkeyPatch, off: str):
    query = 'one two three four five six'
    with patch('utils.conversations.search.client') as client:
        search = client.collections['conversations'].documents.search
        search.return_value = {'hits': []}
        monkeypatch.delenv('OMI_LONG_PLAIN_SEARCH_GUARD_ENABLED', raising=False)
        search_conversations('owner', query)
        guarded = search.call_args.args[0]
        monkeypatch.setenv('OMI_LONG_PLAIN_SEARCH_GUARD_ENABLED', off)
        search_conversations('owner', query)
        baseline = search.call_args.args[0]
        assert not {'num_typos', 'min_len_1typo', 'prefix'}.intersection(baseline)
        assert guarded == dict(baseline, num_typos=1, min_len_1typo=7, prefix=False)


@pytest.mark.parametrize(
    'query, switch, guard, elapsed, outcome, over_4s',
    [
        ('one two three four five six', 'true', 'applied', 4.0, 'ok', 'true'),
        ('one two three four five six', 'off', 'disabled', 3.99, 'ok', 'false'),
        ('short', 'true', 'not_applicable', 0.1, 'ok', 'false'),
        ('one two three four five six', 'true', 'applied', 5.0, 'timeout', 'true'),
        ('one two three four five six', 'off', 'disabled', 4.1, 'cutoff', 'true'),
    ],
)
def test_plain_search_counter(
    monkeypatch: pytest.MonkeyPatch, query: str, switch: str, guard: str, elapsed: float, outcome: str, over_4s: str
):
    monkeypatch.setenv('OMI_LONG_PLAIN_SEARCH_GUARD_ENABLED', switch)
    with (
        patch('utils.conversations.search.client') as client,
        patch('utils.conversations.search.time') as clock,
        patch('utils.conversations.search.OMI_CONVERSATION_PLAIN_SEARCH_TOTAL') as counter,
    ):
        clock.monotonic.side_effect = [0, elapsed]
        search = client.collections['conversations'].documents.search
        search.return_value = {'hits': [], 'search_cutoff': outcome == 'cutoff'}
        if outcome == 'timeout':
            search.side_effect = TimeoutError('Read timed out')
        if outcome == 'ok':
            search_conversations('owner', query)
        else:
            with pytest.raises(ConversationSearchUnavailableError):
                search_conversations('owner', query)
        counter.labels.assert_called_once_with(long_query_guard=guard, over_4s=over_4s)
        counter.labels.return_value.inc.assert_called_once_with()


def test_empty_plain_search_without_filters_skips_index_and_counter():
    with (
        patch('utils.conversations.search.client') as client,
        patch('utils.conversations.search.OMI_CONVERSATION_PLAIN_SEARCH_TOTAL') as counter,
    ):
        assert search_conversations('owner', '  ')['items'] == []
        client.collections.__getitem__.assert_not_called()
        counter.labels.assert_not_called()


@pytest.mark.parametrize(
    'failure, expected',
    [
        ({'search_cutoff': True}, 'search_cutoff'),
        (ApiCall.get_exception(408)(408, 'secret-raw-detail'), 'http_408'),
        (TimeoutError('secret-raw-detail'), 'timeout'),
        (ListReadBudgetExhausted('deadline'), 'timeout'),
        (MaxRetryError(None, '/', ReadTimeoutError(None, '/', 'secret-raw-detail')), 'timeout'),
        (ConnectionResetError('secret-raw-detail'), 'connection'),
        (MaxRetryError(None, '/', NewConnectionError(None, 'secret-raw-detail')), 'connection'),
        (ApiCall.get_exception(503)(503, 'secret-raw-detail'), 'other'),
        (RuntimeError('secret-raw-detail'), 'other'),
    ],
)
def test_keyword_failure_logs_only_closed_class(monkeypatch, caplog, failure, expected):
    monkeypatch.setattr(conversation_search, 'lexical_recall_enabled', lambda: False)
    with patch.object(conversation_search, '_get_typesense_search_client') as get_client:
        get_client.return_value.collections['conversations'].documents.search.side_effect = [failure, failure]
        assert conversation_search.keyword_search_conversation_ids('secret-uid', 'secret-query') == []
        with pytest.raises(ConversationSearchUnavailableError, match='^Keyword index unavailable$') as caught:
            conversation_search.keyword_search_conversation_ids('secret-uid', 'secret-query', raise_on_error=True)

    assert caught.value.error_class == expected
    assert [r.message for r in caplog.records if r.levelname == 'WARNING'] == [
        f'keyword_search_conversation_ids failed, falling back to vector-only: error_class={expected}'
    ] * 2
    assert 'secret-raw-detail' not in caplog.text
    assert 'secret-query' not in caplog.text
    assert 'secret-uid' not in caplog.text


def test_ranked_cutoff_logs_only_closed_class(monkeypatch, caplog):
    monkeypatch.setattr(conversation_search, 'lexical_recall_enabled', lambda: True)
    with patch.object(conversation_search, '_get_typesense_search_client') as get_client:
        get_client.return_value.multi_search.perform.return_value = {'results': [{'search_cutoff': True}]}
        assert conversation_search.keyword_search_conversation_ids('secret-uid', 'Acme contract') == []
    assert caplog.messages == ['ranked conversation keyword search failed error_class=search_cutoff']


def test_ranked_per_search_408_logs_http_status_and_falls_back(monkeypatch, caplog):
    monkeypatch.setattr(conversation_search, 'lexical_recall_enabled', lambda: True)
    with patch.object(conversation_search, '_get_typesense_search_client') as get_client:
        client = get_client.return_value
        client.multi_search.perform.return_value = {'results': [{'code': 408, 'error': 'Request Timeout'}]}
        plain = client.collections['conversations'].documents.search
        plain.return_value = {'hits': []}
        assert conversation_search.keyword_search_conversation_ids('secret-uid', 'Acme contract') == []
        plain.assert_called_once()
    assert 'ranked conversation keyword search failed error_class=http_408' in caplog.messages
    assert 'Request Timeout' not in caplog.text
