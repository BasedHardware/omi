from dataclasses import replace

import pytest

from database.pendant_journal_page import Key, PageConflict, admit, decisions
from utils.batch_pipeline.pendant_journal_wire import Source, encode

S = Source('ab' * 32, 'cd' * 16)
K = Key('ef' * 32, S, 2, 0)
A, B, C = (encode(S, n, (b'\xf8\xff\xfe',))[0] for n in (0, 1, 2))


def test_competing_transport_retries_admit_only_source_difference():
    page, work, statuses = admit(K, None, (A, C), 'aa' * 32)
    assert statuses == ['stored', 'stored']
    assert decisions(K, page, (A, B, C)) == ['stored', 'missing', 'stored']
    p2, w2, outcomes = admit(K, page, (A, B, C), 'bb' * 32)
    assert outcomes == ['stored'] * 3
    assert [e['start'] for e in w2['extents']] == [1]
    assert work['id'] != w2['id']
    assert [e['pack'] for e in p2['entries']] == ['aa' * 32, 'bb' * 32, 'aa' * 32]
    assert admit(K, p2, (A, B, C), 'bb' * 32) == (None, None, ['stored'] * 3)


def test_conflicting_part_never_authorizes_coverage_or_discards_valid_sibling():
    p1, original, _ = admit(K, None, (A,), 'aa' * 32)
    altered = replace(A, sha256='00' * 32)
    p2, work, outcomes = admit(K, p1, (altered, C), 'bb' * 32)
    assert outcomes == ['conflict', 'stored']
    assert p2['entries'][0]['obligation'] == original['id']
    assert [e['start'] for e in work['extents']] == [2]


def test_owner_generation_and_corrupt_page_refuse_every_answer():
    p1, _, _ = admit(K, None, (A,), 'aa' * 32)
    for key in (replace(K, owner_key='ff' * 32), replace(K, generation=3), replace(K, page=1)):
        with pytest.raises(PageConflict):
            decisions(key, p1, (A,))
    with pytest.raises(PageConflict):
        decisions(K, {**p1, 'entries': p1['entries'] * 2}, (A,))
