"""Projection, publication, privacy, and WAL contract replay fixtures."""

from testing.batch_replay.corpus.build import advance, recording, step, upload


def projection_and_edge_cases(case, pair):
    return [
        case(
            'multipart-uninterrupted',
            'B18 B21',
            [upload(), upload('u2')],
            uploads=[recording(projection_parts=2), pair[1]],
            requires=['multipart_projection'],
        ),
        case(
            'part-claim-rotation',
            'B18 B21',
            [
                upload(),
                step('crash', at='after_projection_part'),
                step('pump', who='pump_a'),
                step('checkpoint'),
                upload('u2'),
                advance(121),
                step('pump', who='pump_b'),
                step('projection_settle', who='pump_a', upload='u1'),
            ],
            uploads=[recording(projection_parts=2), pair[1]],
            requires=['multipart_projection', 'crash_hooks'],
        ),
        case(
            'invalid-result-authentication-tag',
            'B19',
            [upload(), step('result', upload='u1', op='corrupt_tag', at='after_result_persist'), upload('u2')],
            uploads=pair,
            requires=['result_mutation'],
        ),
        case(
            'retryable-read-failure',
            'B19',
            [
                upload(),
                upload('u2'),
                step('fault', at='projection_result_read', error='unavailable_once'),
                step('pump', who='pump_a'),
                step('pump', who='pump_b'),
            ],
            uploads=pair,
            requires=['result_mutation', 'crash_hooks'],
        ),
        case('complete-all-siblings', 'B20', [upload()], audio={'u1': {'seconds': 105}}),
        case(
            'usage-commit-with-silent-sibling',
            'B20',
            [
                upload(),
                step('crash', at='after_usage_commit'),
                step('pump', who='pump_a'),
                step('checkpoint'),
                advance(121),
                step('pump', who='pump_b'),
            ],
            audio={'u1': {'seconds': 105, 'silent_repeats': [1]}},
            requires=['crash_hooks'],
        ),
        case(
            'poll-through-publication',
            'B22',
            [
                upload(),
                step('poll', upload='u1'),
                step('lease', who='worker_a'),
                step('complete', who='worker_a'),
                step('poll', upload='u1'),
                step('drain'),
                step('poll', upload='u1'),
            ],
            requires=['manual_worker', 'ledger_poll'],
        ),
        case(
            'foreign-and-deleted-poll',
            'B22',
            [
                upload(),
                step('poll', upload='u1', owner='o2'),
                step('privacy', owner='o1', op='purge'),
                step('poll', upload='u1'),
            ],
            owners={'o1': {}, 'o2': {}},
            requires=['ledger_poll'],
        ),
        case(
            'stale-generation-after-purge',
            'B23',
            [
                upload(),
                step('pause', who='pump_a', at='before_assignment'),
                step('pump', who='pump_a'),
                step('privacy', owner='o1', op='purge'),
                step('privacy', owner='o1', op='recreate'),
                step('resume', who='pump_a'),
                upload('u2'),
            ],
            uploads=pair,
            requires=['crash_hooks'],
        ),
        case(
            'tombstone-scoped-to-conversation',
            'B23',
            [upload(), upload('u2'), step('privacy', owner='o1', op='delete_conversation', upload='u1')],
            uploads=pair,
            requires=['conversation_purge'],
        ),
        case(
            'contention-recomputes-authority',
            'B25',
            [
                upload(),
                step('pause', who='pump_a', at='before_merge_commit'),
                step('pump', who='pump_a'),
                step('privacy', owner='o1', op='purge'),
                step('fault', at='merge_transaction', error='aborted_once'),
                step('resume', who='pump_a'),
            ],
            requires=['transaction_contention', 'crash_hooks'],
        ),
        case(
            'application-error-is-not-contention',
            'B25',
            [upload(), step('fault', at='merge_transaction', error='value_error'), step('pump', who='pump_a')],
            requires=['transaction_contention'],
        ),
        case(
            'bounded-same-owner-shadow',
            'B26',
            [upload(), step('shadow', upload='u1', read_budget=5)],
            requires=['shadow_plan'],
        ),
        case(
            'foreign-shadow-reader-refused',
            'B26',
            [
                upload(),
                step('shadow', upload='u1', read_budget=0),
                step('shadow', upload='u1', owner='o2', read_budget=5),
            ],
            owners={'o1': {}, 'o2': {}},
            requires=['shadow_plan'],
        ),
        case(
            'eof-word-within-tolerance',
            'B27',
            [upload(), upload('u2')],
            uploads=pair,
            audio={'u1': {'seconds': 6.9}, 'u2': {'seconds': 6.904, 'seed': 0}},
            requires=['transcript_clock'],
        ),
        case(
            'eof-word-beyond-tolerance',
            'B27',
            [upload(), step('result', upload='u1', op='word_beyond_eof', at='after_result_persist')],
            requires=['result_mutation', 'transcript_clock'],
        ),
        case(
            'wal-exact-bounds-receipt-replay',
            'B29',
            [upload(), step('drain'), step('set_flag', name='record_wal_handoff_enabled', value=False), upload()],
            uploads=[
                recording(
                    mode='wal_bundle',
                    wal={
                        'file_count': 20,
                        'largest_file_bytes': 16 * 2**20,
                        'total_bytes': 160 * 2**20,
                        'max_frames_in_file': 200000,
                    },
                )
            ],
            requires=['wal_bundle'],
        ),
        case(
            'wal-over-bound-and-mutation',
            'B29',
            [upload(), upload('u2'), upload('u3'), upload('u4'), upload('u5')],
            uploads=[
                recording(mode='wal_bundle', wal={'file_count': 21}),
                recording('u2', mode='wal_bundle', wal={'file_bytes': 16 * 2**20 + 1}),
                recording('u3', mode='wal_bundle', wal={'total_bytes': 160 * 2**20 + 1}),
                recording('u4', mode='wal_bundle', wal={'frames_per_file': 200001}),
                recording('u5', mode='wal_bundle', wal={'mutate_after_inspect': True}),
            ],
            requires=['wal_bundle'],
        ),
    ]
