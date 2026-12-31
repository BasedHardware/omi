import subprocess
import sys

import pytest

from check_firestore_lever_fanout import check

CHART = """env:
  - name: FIRESTORE_READ_LEVERS
    value: '{"a":0,"b":100}'
"""
OVERLAY = """env:
  FIRESTORE_READ_LEVERS: {value: '{"b":100,"a":0}', category: rollout}
"""


def test_one_key_across_surfaces():
    assert check([('chart', CHART, CHART.replace('100', '0')), ('overlay', OVERLAY, OVERLAY.replace('100', '0'))]) == 0


def test_union_across_surfaces(capsys):
    assert check([('chart', CHART, CHART.replace('100', '0')), ('overlay', OVERLAY, OVERLAY.replace(':0', ':1'))]) == 1
    assert '2 keys (a, b)' in capsys.readouterr().out


@pytest.mark.parametrize(
    'comment,expected',
    [
        ('# lever-fanout: reason=incident expires=2999-01-01', 0),
        ('# lever-fanout: reason=incident expires=2000-01-01', 1),
        ('# lever-fanout: expires=2999-01-01', 1),
    ],
)
def test_override(comment, expected):
    assert check([('chart', CHART, CHART.replace('"a":0,"b":100', '"c":1') + comment)]) == expected


def test_historical_fanout():
    rev = 'd04e3ce80a4e3f56a7063ef75eef28e0db99e321'
    result = subprocess.run(
        [sys.executable, 'scripts/check_firestore_lever_fanout.py', '--base', rev + '^', '--head', rev],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1 and 'changes 9 keys' in result.stdout, result.stdout + result.stderr


@pytest.mark.parametrize(
    'before',
    [
        """worker:
  firestoreReadLevers: '{"a":100,"b":100}'
""",
        """environment_shared:
  cloud_run:
    jobs:
      notify:
        env:
          FIRESTORE_READ_LEVERS: {value: '{"a":100,"b":100}'}
""",
    ],
)
def test_worker_and_shared_levers(before):
    assert check([('prod', before, before.replace('100', '0'))]) == 1


def test_removing_a_whole_job_does_not_count_its_lever_map_as_fanout():
    before = """environment_shared:
  cloud_run:
    jobs:
      frame-retention:
        env:
          FIRESTORE_READ_LEVERS: {value: '{\"a\":100,\"b\":100}'}
"""
    after = """environment_shared:
  cloud_run:
    jobs: {}
"""

    assert check([('prod', before, after)]) == 0


def test_removing_only_a_jobs_lever_map_still_counts_as_fanout():
    before = """environment_shared:
  cloud_run:
    jobs:
      frame-retention:
        env:
          FIRESTORE_READ_LEVERS: {value: '{\"a\":100,\"b\":100}'}
"""
    after = """environment_shared:
  cloud_run:
    jobs:
      frame-retention:
        env: {}
"""

    assert check([('prod', before, after)]) == 1


def test_historical_single_key():
    rev = '4bfd126b3d8ac4b9e1c29bab5720c41ddda51049'
    subprocess.run(
        [sys.executable, 'scripts/check_firestore_lever_fanout.py', '--base', rev + '^', '--head', rev], check=True
    )
