"""The Go routing decision over every combination of pin, intake, bucket and recording ownership (SCA-10339)."""

import itertools

import pytest

from config.go_routing import Decision, Intake, admits, decide

ENGINES = (None, 'python', 'to_go', 'go', 'to_python')


def expected(engine, intake, in_bucket, owns):
    if engine == 'to_python':
        return Decision.FINISH_HANDBACK
    if engine in ('to_go', 'go'):
        return Decision.CONTINUE_IN_GO if intake is Intake.OPEN else Decision.WAIT_AND_RETRY
    if owns:
        return Decision.WAIT_AND_RETRY
    return Decision.NEW_TO_GO if intake is Intake.OPEN and in_bucket else Decision.PYTHON


@pytest.mark.parametrize(
    'engine,intake,in_bucket,owns', itertools.product(ENGINES, Intake, (False, True), (False, True))
)
def test_the_full_table(engine, intake, in_bucket, owns):
    assert decide(engine, intake, in_bucket, owns) is expected(engine, intake, in_bucket, owns)


def test_the_properties_that_broke_before():
    for in_bucket in (False, True):  # The percent never applies to an owner already in Go custody.
        assert decide('go', Intake.OPEN, in_bucket) is Decision.CONTINUE_IN_GO
    for intake in (Intake.PAUSED, Intake.UNREADABLE):  # Paused or unreadable is never Python for Go custody.
        for engine in ('to_go', 'go'):
            assert decide(engine, intake, True) is Decision.WAIT_AND_RETRY
        assert decide('python', intake, True) is Decision.PYTHON
        assert decide('to_python', intake, False) is Decision.FINISH_HANDBACK
    assert decide('python', Intake.OPEN, False) is Decision.PYTHON
    assert admits(Decision.NEW_TO_GO) and admits(Decision.CONTINUE_IN_GO)
    assert not any(admits(d) for d in (Decision.WAIT_AND_RETRY, Decision.FINISH_HANDBACK, Decision.PYTHON))
