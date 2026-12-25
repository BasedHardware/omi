"""Chaos sweep, the losses it found, and proof that the checker can see a loss."""

from collections import Counter
import ctypes
from dataclasses import fields
import random
import shutil
import subprocess

import pytest

from testing.replay_harness.chaos_findings import FINDINGS, FIRMWARE, ROOT, locate
from testing.replay_harness.virtual_pendant_chaos import (
    EARLY_RELEASE,
    LIMITS,
    Violation,
    World,
    run,
    schedule,
    shrink,
    sweep,
)
from testing.replay_harness.virtual_pendant_model import DAY, RETENTION, LiveMark, Rules, advance_status

BROKEN = [field.name for field in fields(Rules) if field.name.startswith('broken')]
CORRECTED = Rules(**{field.name: True for field in fields(Rules) if field.name not in BROKEN})
BY_ID = [pytest.param(finding, id=finding.id) for finding in FINDINGS]


def pointers(finding):
    return [locate(*citation) or f'{citation[0]} (cited line is gone)' for citation in finding.citations]


@pytest.mark.parametrize(
    'finding',
    [
        # Strict: when a fix flips the rule's default, the test passes and this marker must go.
        pytest.param(f, id=f.id, marks=pytest.mark.xfail(strict=True, reason=f'{f.title}: {", ".join(pointers(f))}'))
        for f in FINDINGS
    ],
)
def test_audio_survives(finding):
    assert finding.violation not in run(finding.operations)


@pytest.mark.parametrize('finding', BY_ID)
def test_reproduction_is_minimal(finding):
    for index in range(len(finding.operations)):
        shorter = finding.operations[:index] + finding.operations[index + 1 :]
        assert finding.violation not in run(shorter), f'{finding.operations[index]} is not needed'


@pytest.mark.parametrize('finding', [p for p in BY_ID if p.values[0].corrected])
def test_corrected_rule_saves_the_audio(finding):
    left = run(finding.operations, Rules(**{finding.corrected: True}))
    assert {violation.cause for violation in left} <= {'server_lookback'}  # VP-04 needs one truly old file.


@pytest.mark.parametrize('finding', BY_ID)
def test_cited_code_still_exists(finding):
    checked = [
        citation for citation in finding.citations if not citation[0].startswith(FIRMWARE) or (ROOT / FIRMWARE).is_dir()
    ]
    if not checked:
        pytest.skip(f'{FIRMWARE} is not present in this sparse checkout')
    missing = [citation for citation in checked if locate(*citation) is None]
    assert not missing, f'{finding.id} describes code that changed; recheck the model and the finding: {missing}'


def assert_only_named_losses(result):
    """No loss without a finding, so also none where the pendant frees audio the phone has not stored."""
    assert set(result.violating_runs) <= {finding.violation for finding in FINDINGS}


def test_a_short_sweep():
    assert_only_named_losses(sweep(300))
    assert {violation.cause for violation in sweep(300, rules=CORRECTED).violating_runs} <= LIMITS


@pytest.mark.slow
def test_ten_thousand_interleavings():
    result = sweep(10_000)
    assert_only_named_losses(result)
    exercised = Counter({name.split()[0]: count for name, count in result.faults.items()})
    assert not {'kill', 'disconnect', 'ack', 'mark', 'corrupt', 'phone_clock', 'handback'} - set(exercised)


@pytest.mark.slow
def test_corrected_rules_leave_only_hard_limits():
    assert {violation.cause for violation in sweep(10_000, rules=CORRECTED).violating_runs} == LIMITS


@pytest.mark.parametrize(
    'rule,seed,violation',
    [
        ('broken_advance_on_mark', 2, Violation(EARLY_RELEASE, 'pendant_released_unstored_audio')),
        ('broken_ignore_ring_id', 260, Violation(EARLY_RELEASE, 'pendant_released_unstored_audio')),
        ('broken_delete_uploaded', 694, Violation('deleted', 'unexplained')),
    ],
)
def test_checker_sees_a_broken_protocol(rule, seed, violation):
    assert violation in run(schedule(seed), Rules(**{rule: True}))
    assert violation not in run(schedule(seed))


def test_runs_are_deterministic():
    for seed in range(50):
        assert schedule(seed) == schedule(seed)
        assert run(schedule(seed)) == run(schedule(seed))


def test_shrink_keeps_the_violation():
    finding = next(f for f in FINDINGS if f.id == 'VP-02a')
    seed = sweep(50).first_seed[finding.violation]
    small = shrink(schedule(seed), finding.violation)
    assert finding.violation in run(small) and len(small) < len(schedule(seed))


def test_healthy_run_reaches_home():
    world = World()
    for operation in [('connect',), ('speak', 9), ('flush',), ('ring_sync',), ('upload',), ('work',), ('reconcile',)]:
        getattr(world, operation[0])(*operation[1:])
    assert world.server.home >= set(range(9)) and not world.found


@pytest.mark.parametrize('low_disk,days', [(True, 0), (False, RETENTION // DAY + 1)])
@pytest.mark.parametrize(
    'status,server_audio,digest,deleted',
    [
        ('synced', True, 'a' * 64, True),
        ('synced', False, None, False),  # Released by a transcript alone.
        ('synced', False, 'a' * 64, False),
        ('synced', True, None, False),
        ('uploaded', True, 'a' * 64, False),
    ],
)
def test_retention_needs_audio_proof(low_disk, days, status, server_audio, digest, deleted):
    world = World()
    world.phone.store(
        [0], world.now, status=status, synced_at=world.now, server_audio=server_audio, custody_digest=digest
    )
    world.wait(days)
    world.retain(low_disk)
    assert (not world.phone.wals) == deleted


def test_a_committed_upload_is_the_proof_that_frees_the_file():
    world = World()
    for operation in [('connect',), ('speak', 4), ('flush',), ('upload',), ('retain', True)]:
        getattr(world, operation[0])(*operation[1:])
    assert world.phone.wals
    for operation in [('work',), ('reconcile',), ('retain', True)]:
        getattr(world, operation[0])(*operation[1:])
    assert not world.phone.wals


@pytest.fixture(scope='module')
def custody(tmp_path_factory):
    """The shipping custody.c as a host library."""
    compiler = shutil.which('cc')
    source = ROOT / FIRMWARE / 'lib/core/custody.c'
    if not compiler or not source.is_file():
        pytest.skip('a host C compiler and the firmware source are required')
    library = tmp_path_factory.mktemp('custody') / 'custody.so'
    subprocess.run([compiler, '-shared', '-fPIC', '-o', library, source], check=True)
    loaded = ctypes.CDLL(str(library))
    word, half, wide, pointer = ctypes.c_uint32, ctypes.c_uint16, ctypes.c_uint64, ctypes.c_void_p
    loaded.omi_live_mark_reset.argtypes = [pointer]
    loaded.omi_live_mark_note_record.argtypes = [pointer, wide, word, half]
    loaded.omi_live_mark_eval.argtypes = [pointer, wide, wide, pointer, pointer, pointer]
    loaded.omi_live_mark_eval.restype = ctypes.c_bool
    loaded.omi_advance_eval.argtypes = [wide, wide, wide, wide, ctypes.c_bool, wide]
    return loaded


def test_live_mark_port_matches_firmware(custody):
    source = random.Random(0)
    compared = 0
    for _ in range(300):
        state = ctypes.create_string_buffer(128)
        custody.omi_live_mark_reset(state)
        port, session = LiveMark(), 1
        for seq in range(60):
            session += source.random() < 0.1
            index = source.randrange(1 << 16)
            noted = 0 if source.random() < 0.2 else session
            custody.omi_live_mark_note_record(state, seq, noted, index)
            port.note(seq, noted, index)
            committed, read = source.randint(max(0, seq - 2), seq + 1), source.randint(0, seq + 1)
            out = ctypes.c_uint64(), ctypes.c_uint16(), ctypes.c_uint32()
            emitted = custody.omi_live_mark_eval(state, committed, read, *(ctypes.byref(value) for value in out))
            assert port.evaluate(committed, read) == (tuple(value.value for value in out) if emitted else None)
            compared += emitted
    assert compared > 100


def test_advance_port_matches_firmware(custody):
    source = random.Random(1)
    seen = set()
    for _ in range(5_000):
        read = source.randint(0, 9)
        write = read + source.randint(0, 9)
        ring, asked, target = source.randint(1, 2), source.randint(1, 2), source.randint(0, 22)
        status = custody.omi_advance_eval(read, write, ring, asked, True, target)
        expected = advance_status(read, write, ring, asked, target)
        assert (status == 0) == (expected == 'ok')
        seen.add((status, expected))
    # Each refusal has one errno of its own.
    assert len(seen) == 3
