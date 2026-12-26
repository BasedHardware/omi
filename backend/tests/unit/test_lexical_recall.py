"""Keyword recall without vectors: planning, ranking, abstention, and its kill switch (SCA-8709)."""

from unittest.mock import MagicMock

import pytest

from testing.evals.mcp_chat_search_blind_corpus import BLIND_CASES
from testing.evals.mcp_chat_search_corpus import CASES
from testing.evals.mcp_chat_search_eval import documents, metrics, mount_rules, run_cases
from testing.evals.typesense_sim import SimulatedTypesense
from utils.conversations import search
from utils.conversations.mcp_transcript_search import build_transcript_match_snippets
from utils.memory import atom_keyword_index
from utils.retrieval import lexical_recall
from utils.retrieval.lexical_recall import (
    Document,
    LexicalRecallError,
    conversation_missing_words,
    forms,
    keyword_result_header,
    plan_query,
    rank_documents,
    spoken_phrase,
)


@pytest.fixture
def recall_on(monkeypatch):
    monkeypatch.setenv('OMI_LEXICAL_RECALL_ENABLED', 'true')


def _words(query):
    return [concept.word for concept in plan_query(query).concepts]


def _hit(cid, title='', overview='', created_at=1, **extra):
    document = {'id': cid, 'structured': {'title': title, 'overview': overview}, 'created_at': created_at, **extra}
    return {'document': document}


def _client(*hits):
    client = MagicMock()
    client.multi_search.perform.return_value = {'results': [{'hits': list(hits)}]}
    return client


def test_plan_keeps_only_words_that_say_what_the_question_is_about():
    assert _words('What did Maria say about the pricing last week?') == ['Maria', 'pricing']
    assert _words('¿Qué dijo la directora sobre las inscripciones?') == ['directora', 'inscripciones']
    assert _words('京都の旅館は誰が予約する？') == ['京都', '旅館', '予約']
    assert _words('猫') == ['猫']


def test_plan_of_a_question_made_of_recall_words_keeps_them():
    assert _words('our last conversation') == ['last', 'conversation']
    assert not plan_query('what did we do about it')
    assert not plan_query('  ?! ')


def test_inflections_meet_and_lookalikes_do_not():
    assert forms('pricing') & forms('prices')
    assert forms('planning') & forms('plan')
    assert not forms('plane') & forms('plan')


@pytest.mark.parametrize(
    'word, base',
    [
        *(('running', 'run'), ('planning', 'plan'), ('pricing', 'price'), ('caring', 'care'), ('noted', 'note')),
        *(('rating', 'rate'), ('typed', 'type'), ('hired', 'hiring'), ('solving', 'solve'), ('discussed', 'discuss')),
        *(('talked', 'talk'), ('working', 'work'), ('cleaned', 'clean'), ('played', 'play'), ('fixed', 'fix')),
        *(('visited', 'visit'), ('opened', 'open'), ('calling', 'call')),
    ],
)
def test_inflected_verbs_meet_their_base(word, base):
    assert forms(word) & forms(base)


@pytest.mark.parametrize(
    'query, lookalike', [('what I noted yesterday', 'not'), ('caring', 'car'), ('rating', 'rat'), ('hoping', 'hop')]
)
def test_a_verb_that_lost_its_e_never_matches_the_shorter_word(query, lookalike):
    plan = plan_query(query)
    assert rank_documents(plan, [Document('d', lookalike, f'It was {lookalike} there.')]) == []
    assert lookalike not in {term for search in plan.searches() for term in search['q'].split()}


def test_the_engine_is_asked_for_both_spellings_of_a_verb_that_lost_its_e():
    rows = [
        {'id': word, 'userId': 'owner', 'discarded': False, 'structured.title': word, 'created_at': 1}
        for word in ('price', 'pricing', 'priced')
    ]
    found = lexical_recall.recall_documents(
        SimulatedTypesense({'c': rows}),
        'c',
        plan_query('zebra priced'),
        query_by='structured.title',
        filter_by='userId:=owner',
        include_fields='id',
        want=5,
    )
    assert {row['id'] for row in found} == {'price', 'pricing', 'priced'}


def test_search_fan_out_is_bounded_for_a_huge_query():
    plan = plan_query(' '.join(f'doctor{i} salary pricing contract flight' for i in range(500)))
    assert len(plan.concepts) <= lexical_recall.MAX_CONCEPTS
    assert len(plan.searches()) <= lexical_recall.MAX_SEARCHES


def test_relevance_beats_recency_and_ties_go_to_the_newest():
    plan = plan_query('Acme contract discount')
    rows = [
        Document('newest', 'Standup', 'A contract came up briefly.', 300),
        Document('older', 'Acme contract', 'Acme wants a discount.', 100),
        Document('newer', 'Acme contract', 'Acme wants a discount.', 200),
    ]
    assert [hit.id for hit in rank_documents(plan, rows)] == ['newer', 'older']


def test_one_shared_word_out_of_three_is_not_a_result():
    plan = plan_query('kubernetes migration Beatrice')
    assert rank_documents(plan, [Document('d', 'Database', 'The Postgres migration is done.')]) == []


def test_missing_words_are_named_and_synonyms_do_not_count_as_missing():
    rows = [
        {'structured': {'title': 'Visit', 'overview': 'The doctor called.'}, 'transcript_segments': [{'text': 'x'}]}
    ]
    assert conversation_missing_words('what did the physician say about surgery', rows) == ['surgery']
    assert conversation_missing_words('surgery', []) == []


def test_general_dictionary_reaches_words_the_short_list_lacks():
    plan = plan_query('where did I put the bungalow keys')
    assert 'cottage' not in ' '.join(lexical_recall.GROUPS)
    rows = [Document('d', 'Cottage Keys', 'The cottage keys are with Ann.'), Document('x', 'Car', 'The car is ready.')]
    assert [hit.id for hit in rank_documents(plan, rows)] == ['d']
    assert conversation_missing_words('bungalow', [{'structured': {'title': 'Cottage'}}]) == []


def test_a_missing_name_outweighs_a_shared_ordinary_word():
    row = Document('d', '', 'Asked how hotel points expire.')
    assert rank_documents(plan_query('the hotel in Reykjavik'), [row]) == []
    # The opening word is capitalised in any question.
    assert [concept.name for concept in plan_query('Hotel in Reykjavik').concepts] == [False, True]


def test_a_known_phrase_does_not_hide_the_names_around_it():
    plan = plan_query('Anna sent the real estate contract for Reykjavik')
    assert [c.word for c in plan.concepts if c.name] == ['Reykjavik']
    assert 'property' in [c.word for c in plan.concepts]
    rows = [{'structured': {'title': 'Property contract', 'overview': 'Anna sent it.'}}]
    assert conversation_missing_words('Anna sent the real estate contract for Reykjavik', rows) == ['Reykjavik']


def test_a_missing_verb_does_not_hide_the_thing_asked_about():
    rows = [Document('d', '', 'The user drives a 2019 Honda Civic.')]
    assert [hit.id for hit in rank_documents(plan_query('what vehicle do they own'), rows)] == ['d']


def test_words_are_named_missing_only_when_half_are_or_a_name_is():
    rows = [{'structured': {'title': 'Acme contract', 'overview': 'A discount for two years.'}}]
    assert conversation_missing_words('acme contract discount clause', rows) == []
    assert conversation_missing_words('acme contract discount with Beatrice', rows) == ['Beatrice']
    assert conversation_missing_words('acme warehouse inventory', rows) == ['warehouse', 'inventory']


def test_result_header_never_claims_semantic_search_and_names_what_is_missing():
    header = keyword_result_header('Berlin warehouse', 2, ['Berlin'])
    assert header.startswith('2 conversations whose title or summary shares words')
    assert 'semantic' not in header
    assert "Not found in any of them: 'Berlin'" in header
    assert 'Not found' not in keyword_result_header('Reno warehouse', 1, [])


def test_spoken_phrase_quotes_the_line_that_holds_the_words():
    segments = [{'text': 'Drop me a note.'}, {'text': 'Fine, and we remove the free tier after launch.'}]
    phrase = spoken_phrase('Who said we should drop the free tier?', segments)
    assert phrase == 'free tier'
    assert build_transcript_match_snippets(segments, phrase)
    assert spoken_phrase('Who dropped the enterprise tier?', segments) is None
    assert spoken_phrase('tier', None) is None


def test_every_search_carries_the_owner_and_date_filter(monkeypatch, recall_on):
    client = _client(_hit('c1', 'Acme contract'))
    monkeypatch.setattr(search, 'client', client)
    assert search.keyword_search_conversation_ids('owner', 'Acme contract', start_date=5, end_date=9) == ['c1']
    searches = client.multi_search.perform.call_args.args[0]['searches']
    assert len(searches) > 1
    assert {s['filter_by'] for s in searches} == {
        'userId:=owner && discarded:=false && created_at:>=5 && created_at:<=9'
    }


def test_locked_and_quarantined_conversations_never_surface(monkeypatch, recall_on):
    client = _client(
        _hit('locked', 'Acme contract', is_locked=True),
        _hit('quarantined', 'Acme contract', pre_pairing_quarantined=True),
        _hit('open', 'Acme contract'),
    )
    monkeypatch.setattr(search, 'client', client)
    assert search.keyword_search_conversation_ids('owner', 'Acme contract') == ['open']


def test_pages_do_not_overlap(monkeypatch, recall_on):
    client = _client(*(_hit(f'c{i}', 'Acme contract', created_at=i) for i in range(5)))
    monkeypatch.setattr(search, 'client', client)
    pages = [search.keyword_search_conversation_ids('owner', 'Acme', limit=2, page=p) for p in (1, 2, 3)]
    assert pages == [['c4', 'c3'], ['c2', 'c1'], ['c0']]


def test_rejected_multi_search_falls_back_to_the_single_search(monkeypatch, recall_on):
    client = MagicMock()
    client.multi_search.perform.return_value = {'results': [{'code': 401, 'error': 'Forbidden'}]}
    monkeypatch.setattr(search, 'client', client)
    monkeypatch.setattr(search, 'search_conversations', lambda **kwargs: {'items': [{'id': 'legacy'}]})
    assert search.keyword_search_conversation_ids('owner', 'Acme') == ['legacy']


def test_an_index_outage_is_reported_once_without_a_second_wait(monkeypatch, recall_on):
    client = MagicMock()
    client.multi_search.perform.side_effect = TimeoutError('timed out')
    legacy = MagicMock()
    monkeypatch.setattr(search, 'client', client)
    monkeypatch.setattr(search, 'search_conversations', legacy)
    assert search.keyword_search_conversation_ids('owner', 'Acme') == []
    with pytest.raises(search.ConversationSearchUnavailableError):
        search.keyword_search_conversation_ids('owner', 'Acme', raise_on_error=True)
    legacy.assert_not_called()


def test_a_memory_index_outage_is_not_waited_out_twice(monkeypatch, recall_on):
    monkeypatch.setenv('TYPESENSE_HOST', 'index.invalid')
    client = MagicMock()
    client.multi_search.perform.side_effect = TimeoutError('timed out')
    monkeypatch.setattr(atom_keyword_index, '_typesense_client', lambda: client)
    monkeypatch.setattr(atom_keyword_index, 'user_allows_atom_keyword_index', lambda *a, **k: True)
    assert atom_keyword_index.keyword_search_memory_ids('owner', 'Acme') == []
    client.multi_search.perform.assert_called_once()
    client.collections.__getitem__.return_value.documents.search.assert_not_called()


def test_recall_error_when_no_search_succeeds():
    client = MagicMock()
    client.multi_search.perform.return_value = {'results': [{'code': 404, 'error': 'x'}]}
    with pytest.raises(LexicalRecallError):
        lexical_recall.recall_documents(
            client, 'c', plan_query('Acme'), query_by='a', filter_by='b', include_fields='id', want=5
        )


def test_switch_off_restores_the_single_newest_first_search(monkeypatch):
    monkeypatch.setenv('OMI_LEXICAL_RECALL_ENABLED', 'false')
    client = MagicMock()
    client.collections.__getitem__.return_value.documents.search.return_value = {'hits': []}
    monkeypatch.setattr(search, 'client', client)
    search.keyword_search_conversation_ids('owner', 'What about Acme')
    client.multi_search.perform.assert_not_called()
    params = client.collections['conversations'].documents.search.call_args.args[0]
    assert (params['q'], params['sort_by']) == ('What about Acme', 'created_at:desc')
    candidates = [{'content': 'Acme', 'vector_score': 0.0}]
    atom_keyword_index.score_candidates_by_words('Acme', candidates)
    assert candidates[0]['vector_score'] == 0.0
    assert not any(mount_rules(improved=False).values())


def test_chat_mount_carries_a_rule_for_every_rating_reason():
    assert all(mount_rules(improved=True).values())


# The full 150-case run is the CLI. Half the held-out split keeps each test inside the unit budget.
HOLDOUT = [case for case in CASES if case.split == 'holdout'][::2]


def test_golden_eval_floor_on_held_out_cases():
    after = run_cases(SimulatedTypesense(documents()), improved=True, cases=HOLDOUT)
    assert metrics(after)['recall@5'] >= 0.80
    assert sum(outcome.passed for outcome in after) / len(after) >= 0.75


# The honest numbers. If one drops, fix the ranking; never add a word for one of these cases.
def _unseen(cases):
    return metrics(run_cases(SimulatedTypesense(documents(blind=True)), improved=True, cases=cases))


def test_unseen_questions_still_find_their_record():
    after = _unseen([case for case in BLIND_CASES if case.expected][::2])
    assert after['recall@5'] >= 0.50
    assert after['warned_on_correct'] <= 0.20


def test_unseen_traps_still_return_nothing():
    assert _unseen([case for case in BLIND_CASES if not case.expected])['trap_abstention'] >= 0.75


def test_golden_eval_is_deterministic_and_beats_the_kill_switch():
    engine, sample = SimulatedTypesense(documents()), HOLDOUT[::3]
    after = run_cases(engine, improved=True, cases=sample)
    assert after == run_cases(engine, improved=True, cases=sample)
    before = run_cases(engine, improved=False, cases=sample)
    assert sum(outcome.passed for outcome in before) < sum(outcome.passed for outcome in after)
