"""One invented account with 150 planted facts must stay findable through every path."""

from collections import Counter

import pytest

from testing.evals import recall_account as account
from testing.evals import recall_account_corpus as corpus
from utils.memory.recent_word_candidates import RECENT_SCAN_LIMIT


@pytest.fixture(scope='module')
def answers():
    return account.run()


def _score(answers, *, index_up):
    score = {}
    for answer in answers:
        if answer.index_up is index_up:
            score.setdefault(answer.group, Counter())[answer.outcome] += 1
    return {group: (count[account.FOUND], count[account.COULD_NOT_LOOK]) for group, count in score.items()}


def test_the_account_holds_150_facts_and_no_question_gives_its_answer_away():
    facts = [fact for name, group in vars(corpus).items() if name.isupper() for fact in group]
    assert len(facts) == 150
    assert {fact[0] for fact in facts} == {'en', 'es', 'ja'}
    for _language, text, question, answer in facts:
        assert answer in text and answer not in question


def test_no_saved_fact_is_ever_reported_as_absent(answers):
    assert [(a.group, a.index_up, a.fact[2]) for a in answers if a.outcome == account.NOT_FOUND] == []


def test_found_and_could_not_look_with_the_index_up(answers):
    """Exact, so a change that finds more updates this table. Unspaced Japanese tasks are the open gap."""
    assert _score(answers, index_up=True) == {
        'memories: in the newest 100': (25, 0),
        'memories: older': (35, 0),
        'memories: older, through chat': (35, 0),
        'memories: only the index reaches them': (10, 0),
        'memories: nothing reaches them': (0, 5),
        'tasks: open, in the newest 100': (4, 1),
        'tasks: open, older': (14, 4),
        'tasks: open, past the newest 1,000': (0, 3),
        'tasks: finished': (2, 2),
        'conversations: title or summary, chat': (24, 0),
        'conversations: title or summary, desktop': (24, 0),
        'spoken only: transcript search': (21, 0),
        'spoken only: ordinary search, chat': (0, 21),
    }


def test_what_needs_the_index_is_admitted_when_it_is_down(answers):
    down, up = _score(answers, index_up=False), _score(answers, index_up=True)
    needs_index = {
        'memories: only the index reaches them': (0, 10),
        'conversations: title or summary, chat': (0, 24),
        'conversations: title or summary, desktop': (0, 24),
    }
    assert down == {**up, **needs_index}


def test_no_question_reads_more_than_its_bound(answers):
    most = max(answer.reads for answer in answers if answer.group.startswith('memories'))
    # The scan, 200 to resolve duplicates, 60 hydrated, and the account document.
    assert 100 < most <= RECENT_SCAN_LIMIT + 300
