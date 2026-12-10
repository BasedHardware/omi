"""Explicit restart and interleaving inputs. Hook names are part of the case format."""

from testing.batch_replay.corpus.build import advance, make_case, recording, step, upload

# A one-shot crash is armed before the operation under test. Keep delay beyond the
# lease so the second pump must recover instead of continuing the first attempt.
CRASH_BOUNDARIES = (
    ('admission_commit', 'B02 B03'),
    ('paid_start', 'B14 B15'),
    ('result_persist', 'B11 B14'),
    ('merge_commit', 'B17'),
    ('assignment', 'B18 B20'),
    ('projection_part', 'B18 B21'),
    ('projection_claim', 'B21'),
    ('enrichment_mark', 'B20 B21'),
    ('usage_commit', 'B20'),
)


def fault_cases():
    cases = []
    pair = [recording(), recording('u2', capture=40)]
    for boundary, rules in CRASH_BOUNDARIES:
        for edge in ('before', 'after'):
            crash = step('crash', at=f'{edge}_{boundary}')
            if boundary == 'admission_commit':
                script = [crash, upload(), step('checkpoint'), advance(121), upload(), upload('u2')]
            else:
                script = [
                    upload(),
                    crash,
                    step('pump', who='pump_a'),
                    step('checkpoint'),
                    upload('u2'),
                    advance(121),
                    step('pump', who='pump_b'),
                ]
            cases.append(
                make_case(
                    f'f-{edge}-{boundary.replace("_", "-")}',
                    'F',
                    rules,
                    script,
                    uploads=pair,
                    requires=['crash_hooks'],
                    audio={'u1': {'seconds': 105}, 'u2': {}},
                )
            )
    cases.extend(
        [
            make_case(
                'f-double-pull-claim',
                'F',
                'B09 B10',
                [
                    upload(),
                    upload('u2'),
                    step('pause', who='pump_a', at='after_pull_claim'),
                    step('pump', who='pump_a'),
                    step('pump', who='pump_b'),
                    advance(121),
                    step('pump', who='pump_b'),
                    step('resume', who='pump_a'),
                ],
                uploads=pair,
                requires=['crash_hooks'],
            ),
            make_case(
                'f-double-merge-head',
                'F',
                'B17',
                [
                    upload(),
                    upload('u2'),
                    step('pause', who='pump_a', at='before_merge_commit'),
                    step('pump', who='pump_a'),
                    step('pump', who='pump_b'),
                    step('resume', who='pump_a'),
                ],
                uploads=pair,
                requires=['crash_hooks'],
            ),
            make_case(
                'f-contention-authority-rotation',
                'F',
                'B23 B25',
                [
                    upload(),
                    step('pause', who='pump_a', at='before_assignment'),
                    step('pump', who='pump_a'),
                    step('fault', at='projection_transaction', error='aborted_once'),
                    step('privacy', owner='o1', op='purge'),
                    step('privacy', owner='o1', op='recreate'),
                    step('resume', who='pump_a'),
                    upload('u2'),
                ],
                uploads=pair,
                requires=['crash_hooks', 'transaction_contention'],
            ),
            make_case(
                'f-contention-owner-advances',
                'F',
                'B17 B25',
                [
                    upload(),
                    upload('u2'),
                    step('pause', who='pump_a', at='before_merge_commit'),
                    step('pump', who='pump_a'),
                    step('pump', who='pump_b'),
                    step('fault', at='merge_transaction', error='aborted_once'),
                    step('resume', who='pump_a'),
                ],
                uploads=pair,
                requires=['crash_hooks', 'transaction_contention'],
            ),
        ]
    )
    return cases
