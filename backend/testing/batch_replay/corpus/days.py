"""Reduced synthetic replay inputs for the named pipeline_sim scenarios."""

from testing.batch_replay.corpus.build import advance, entitlement, make_case, recording, step, upload


def day(name, rules, waves, *, owners=5, extras=None, before=None, modes=None, **kwargs):
    uploads = []
    script = []
    audio = {}
    preseeded = {ref for action in kwargs.get('setup', []) for ref in action['uploads']}
    for now, arrivals in waves:
        script.append(advance(now))
        script.extend((before or {}).get(now, []))
        for owner, capture in arrivals:
            index = len(uploads) + 1
            ref = f'u{index}'
            mode = modes.get(index, 'sync_v2') if modes else 'sync_v2'
            uploads.append(recording(ref, owner, capture, mode))
            audio[ref] = {'seed': index, 'seconds': 35 if index % 3 else 70}
            if ref not in preseeded:
                script.append(upload(ref))
        script.extend((extras or {}).get(now, []))
        script.extend([step('drain'), step('checkpoint')])
    return make_case(
        f'd-{name.replace("_", "-")}',
        'D',
        rules,
        script,
        uploads=uploads,
        owners={f'o{i}': {} for i in range(1, owners + 1)},
        audio=audio,
        **kwargs,
    )


def steady(count=5, times=(0, 600, 1200, 1800, 2400, 3000)):
    return [(now, [(f'o{i}', now - i) for i in range(1, count + 1)]) for now in times]


def day_cases():
    return [
        day(
            'burst_owner_serial_sequencer',
            'B09 B17',
            [
                (60, [('o1', -60 * i) for i in range(30, 0, -1)]),
                *steady(times=(660, 1260, 1860)),
            ],
            scenario='burst_owner_serial_sequencer',
            requires=['legacy_sequencer'],
            flags={'per_owner_concurrency': 1},
        ),
        day('mixed_fleet_steady', 'B03 B09 B17 B20', steady(), scenario='mixed_fleet_steady'),
        day(
            'provider_exhaustion_window',
            'B12 B13 B14 B15',
            steady(times=(0, 900, 1200, 1800, 2700, 3000)),
            scenario='provider_exhaustion_window',
            flags={'provider_recovery': True},
            faults={f'u{i}@0-70s': 'empty_once' for i in range(6, 16)},
            requires=['provider_intents'],
        ),
        day(
            'revision_replacement_mid_run',
            'B14 B20 B21',
            steady(times=(0, 500, 1000)) + [(1500, [])] + steady(times=(1650, 2100, 2600)),
            scenario='revision_replacement_mid_run',
            extras={
                1500: [
                    step('crash', at='after_enrichment_mark'),
                    step('pump', who='pump_a'),
                    step('restart', who='pump_a'),
                    advance(1621),
                ],
            },
            requires=['crash_hooks', 'revision_restart'],
        ),
        day(
            'stale_finalize_targets',
            'B02 B20 B23',
            steady(),
            scenario='stale_finalize_targets',
            extras={
                0: [
                    step('retarget', upload='u1', to_upload='u6'),
                    step('privacy', owner='o2', op='delete_conversation', upload='u2'),
                    upload('u3'),
                ]
            },
            requires=['retarget', 'conversation_purge'],
        ),
        day(
            'privacy_blocked_users',
            'B13 B23',
            steady(),
            scenario='privacy_blocked_users',
            before={0: [step('privacy', owner='o2', op='purge')]},
            extras={600: [step('privacy', owner='o1', op='purge')]},
            faults={'u6@0-35s': 'empty_once'},
            requires=['customer_authority'],
        ),
        day(
            'summary_behind_transcription',
            'B18 B20 B21',
            [(now, [(f'o{i}', now - n * 35) for i in range(1, 6) for n in range(3)]) for now in (0, 900, 1800, 2700)],
            scenario='summary_behind_transcription',
            flags={'summary_pool': 'shared'},
            extras={
                900: [
                    step('pause', who='transcription', at='before_provider_settle'),
                    step('pump', who='transcription'),
                    step('pump', who='summary'),
                    step('resume', who='transcription'),
                ]
            },
            requires=['crash_hooks', 'summary_pool'],
        ),
        day(
            'backlog_flood_fresh_latency',
            'B08 B09 B17 B21',
            [
                *steady(times=(0,)),
                (
                    600,
                    [(f'o{i}', -70 * (23 - n)) for i in range(1, 6) for n in range(22)]
                    + [(f'o{i}', 600) for i in range(1, 6)],
                ),
                *steady(times=(1200, 1800, 2400, 3000)),
            ],
            scenario='backlog_flood_fresh_latency',
            extras={
                600: [step('release_settled', uploads=[f'u{i}' for i in range(6, 116)]), step('checkpoint')],
            },
            setup=[step('seed_settled', uploads=[f'u{i}' for i in range(6, 116)])],
            flags={'backlog_release_meter': True},
            requires=['settled_backlog'],
        ),
        day(
            'allowance-cohort-rollover',
            'B08 B09 B17',
            steady(),
            extras={
                600: [entitlement('o1', 4, True), entitlement('o2', 4, True)],
                1800: [entitlement('o2', 5), entitlement('o1', 5)],
            },
        ),
        day(
            'mixed-custody-day',
            'B03 B05 B20 B28 B29',
            steady(),
            modes={2: 'record', 8: 'wal_bundle', 16: 'record', 23: 'wal_bundle'},
            extras={
                0: [step('record_seal', upload='u2', proof='valid')],
                1800: [step('record_seal', upload='u16', proof='valid')],
            },
            requires=['record_seal', 'wal_bundle'],
        ),
    ]
