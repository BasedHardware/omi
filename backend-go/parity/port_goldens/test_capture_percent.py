"""Replay the same in-bucket P1 page against the golden used by TestCorpusCapturePoll."""

import hashlib
import json
import os
from pathlib import Path

import pytest

from parity.port_goldens.__main__ import _record_one, _refuse_credentials, loopback_emulator_host


@pytest.mark.skipif(not os.getenv('FIRESTORE_EMULATOR_HOST'), reason='requires with-firestore.sh')
def test_capture_percent_does_not_change_the_go_golden():
    _refuse_credentials()
    host = loopback_emulator_host()
    corpus = Path(__file__).resolve().parents[1] / 'corpus' / 'conversations-read'
    case = json.loads((corpus / 'conversations-read-capture-compact-empty.json').read_text())
    uid = 'uid-test-conv-capture-compact-empty'
    assert dict(case['when']['headers'])['Authorization'].endswith(uid)
    digest = hashlib.sha256(f'home-list-transcript-v1:{uid}'.encode()).digest()
    assert int.from_bytes(digest[:4], 'big') < 2**30
    assert case['then']['body'][0]['status'] == 'in_progress'
    reads = []
    pages = []
    for percent in (0, 25):
        case['given']['env']['OMI_HOME_LIST_TRANSCRIPT_V1_PERCENT'] = str(percent)
        result = _record_one(case, percent, host)
        assert not result['errors'], result['errors']
        pages.append({key: result['then'][key] for key in ('status', 'headers', 'body')})
        reads.append(result['then']['cost']['firestore_reads'])
    assert dict(case['when']['query']) == {
        'include_discarded': 'false', 'limit': '1', 'offset': '0', 'statuses': 'in_progress'
    }
    assert pages[0] == pages[1]
    assert pages[0] == {key: case['then'][key] for key in pages[0]}
    assert reads[1] == reads[0] + 1
