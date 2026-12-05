"""Reference scoring for re-transcription hill-climbs: tokens, consensus, clock alignment, the CLI.

Synthetic transcripts only (no real ids or text).
"""

import csv
import json
import os
import stat

import pytest

from testing.pipeline_lab import cli
from testing.pipeline_lab.retranscribe import reference_score as rs

T0 = 1_800_000_000.0
WINDOW = rs.Window(T0, T0 + 1200)  # 20 minutes keeps the alignment search inside the fast-test budget
SENTENCES = [
    '我们今天 discuss the roadmap for launch',
    '晚饭吃火锅 with mom and dad tonight',
    'the conference invite is for my brother',
    '这个白菜很好吃 please pass the mushrooms',
    'we tested four recorders at dinner',
    '明天几点回去 who drives to the station',
]


def speech(shift=0.0, every=20.0, minutes=20, garble=False):
    out = []
    for i in range(int(minutes * 60 / every)):
        text = SENTENCES[i % len(SENTENCES)]
        if garble:
            text = 'plod the b microsoft pro ' + text.split()[-1]
        out.append((T0 + i * every + shift, f'{text} item{i} marker{i * 7}'))
    return out


def test_tokens_ignore_spacing_and_case():
    assert rs.tokens('我 们 Roadmap') == rs.tokens('我们 roadmap') == ['我们', 'roadmap']
    assert rs.tokens('好') == ['好']
    assert rs.tokens("Don't STOP") == ["don't", 'stop']


def test_consensus_needs_two_witnesses_within_a_minute():
    a = rs.buckets([(T0 + 10, 'alpha beta')], WINDOW)
    b = rs.buckets([(T0 + 70, 'alpha gamma')], WINDOW)
    c = rs.buckets([(T0 + 600, 'beta')], WINDOW)
    agreed = rs.consensus([a, b, c])
    assert dict(agreed[0]) == {'alpha': 1} and dict(agreed[1]) == {'alpha': 1}


def test_a_faithful_transcript_outscores_a_garbled_one():
    refs = {'x': speech(), 'y': speech()}
    good = rs.score(speech(), refs, WINDOW)
    bad = rs.score(speech(garble=True), refs, WINDOW)
    assert good['consensus_recall'] > 0.95 and good['precision'] > 0.95
    assert bad['f1'] < 0.5 < 0.9 < good['f1']


def test_alignment_recovers_drifting_reference_clocks():
    anchor = speech()
    late = speech(shift=150.0)  # a device whose clock runs two and a half minutes late
    raw = rs.score(anchor, {'x': late, 'y': late}, WINDOW)
    aligned = rs.align({'x': late, 'y': late}, anchor, WINDOW)
    fixed = rs.score(anchor, aligned, WINDOW)
    assert fixed['f1'] > 0.9 and raw['f1'] < fixed['f1'] - 0.2
    assert rs.warp([])(T0) == T0


def test_leave_one_out_scores_each_device_on_its_own_column():
    refs = {'x': speech(), 'y': speech(), 'z': speech()}
    columns = rs.leave_one_out({'arm': speech(), **refs}, refs, WINDOW)
    assert set(columns['arm']) == {'x+y+z', 'x+y', 'x+z', 'y+z'}
    assert set(columns['x']) == {'y+z'} and set(columns['z']) == {'x+y'}


def test_covered_minutes_need_most_of_a_minute():
    assert rs.covered_minutes([(T0, T0 + 130), (T0 + 600, T0 + 620)], WINDOW) == {0, 1}
    assert rs.covered_minutes([(T0 - 100, T0 + 50)], WINDOW) == {0}


def test_wrong_script_counts_hangul_and_vietnamese_only():
    assert rs.wrong_script_chars([(T0, '여기요 Chị lấy 我们 café')]) == 3 + 2  # 여기요, ị and ấ


def test_score_cli_writes_private_scores(tmp_path, capsys):
    from datetime import datetime, timezone

    refs = tmp_path / 'refs.csv'
    with open(refs, 'w', newline='', encoding='utf-8') as handle:
        w = csv.DictWriter(handle, fieldnames=['time', 'device', 'text'])
        w.writeheader()
        for device in ('x', 'y'):
            for t, text in speech(shift=90.0):  # the references' clock runs 90 s late
                naive = datetime.fromtimestamp(t, timezone.utc).replace(tzinfo=None)
                w.writerow({'time': naive.isoformat(), 'device': device, 'text': text})
    arm = tmp_path / 'arm.jsonl'
    arm.write_text('\n'.join(json.dumps([t, x]) for t, x in speech()))
    out = tmp_path / 'scores'
    start = datetime.fromtimestamp(T0, timezone.utc).isoformat()
    end = datetime.fromtimestamp(T0 + 1200, timezone.utc).isoformat()
    code = cli.main(
        [
            'retranscribe',
            'score',
            '--references',
            str(refs),
            '--reference-device',
            'x',
            '--reference-device',
            'y',
            '--system',
            f'arm={arm}',
            '--start',
            start,
            '--end',
            end,
            '--out',
            str(out),
        ]
    )
    assert code == 0
    scores = json.loads((out / 'scores.json').read_text())
    assert scores['columns']['arm']['x+y']['f1'] > 0.9
    assert stat.S_IMODE(os.stat(out).st_mode) == 0o700
    assert 'arm: ' in capsys.readouterr().out


def test_score_cli_refuses_one_reference(tmp_path, capsys):
    refs = tmp_path / 'refs.csv'
    refs.write_text('time,device,text\n2026-01-01T00:00:00,x,hello\n')
    arm = tmp_path / 'arm.jsonl'
    arm.write_text('[1, "hello"]\n')
    code = cli.main(
        [
            'retranscribe',
            'score',
            '--references',
            str(refs),
            '--reference-device',
            'x',
            '--system',
            f'arm={arm}',
            '--start',
            '2026-01-01T00:00:00Z',
            '--end',
            '2026-01-01T01:00:00Z',
            '--out',
            str(tmp_path / 'o'),
        ]
    )
    assert code == 2 and 'two reference devices' in capsys.readouterr().err
