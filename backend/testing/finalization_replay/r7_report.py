"""W2's per-case R7 report plus the independent fresh-assignment meter."""

from testing.finalization_replay.read_sources import attributed

COUNTS = ('reads', 'writes', 'deletes', 'provider_calls')
ARCHIVED_TOTALS = dict(zip(COUNTS, (217, 257, 0, 0), strict=True))


def assignment_report(results):
    cases = []
    for python, go in zip(results['python'], results['go'], strict=True):
        if python['case'] != go['case']:
            raise ValueError('assignment returned different case names')
        pair = {
            side: {key: value for key, value in row.items() if key != 'case'}
            for side, row in [('python', python), ('go', go)]
        }
        match = all(python[key] == go[key] for key in COUNTS)
        cases.append({'case': python['case'], **pair, 'counts_match': match})
    totals = {side: {key: sum(row[key] for row in rows) for key in COUNTS} for side, rows in results.items()}
    passed = (
        len(cases) == 42
        and all(row['counts_match'] and row['python']['hold_pending'] and row['go']['hold_pending'] for row in cases)
        and all(row == ARCHIVED_TOTALS for row in totals.values())
    )
    return {'status': 'pass' if passed else 'blocked', 'totals': totals, 'cases': cases}


def pair_cases(sides, assignment_cases):
    paired = []
    for python, go, assignment in zip(sides['python'], sides['go'], assignment_cases, strict=True):
        if python['name'] != go['name'] or python['name'] != assignment['case']:
            raise ValueError('R7 phases returned different case names')
        paired.append(
            {
                **python,
                **go,
                'errors': {**python['errors'], **go['errors']},
                'assignment': {side: assignment[side] for side in ('python', 'go')},
            }
        )
    return paired


def audit_entrypoints(report, observations, contract):
    """Keep measurements visible while refusing to certify unapproved seams."""
    violations = []
    for case, report_case in zip(observations, report['cases'], strict=True):
        expected = contract['overrides'].get(case['name'], contract['default'])
        paths = {side: case.get(side, {}).get('replay_entrypoints', []) for side in ('go', 'python')}
        report_case['entrypoints'] = paths
        held = case.get('go', {}).get('held_assignment') or {}
        report_case['held_assignment'] = held
        if (
            held.get('source_existed_before_assignment') is not False
            or held.get('owner_present_at_assignment') is not False
            or held.get('hold_pending_at_assignment') is not True
            or not held.get('source_revision')
            or not held.get('outbox_key')
        ):
            violations.append({'case': case['name'], 'side': 'go', 'problem': 'missing_fresh_held_assignment'})
        else:
            if (case.get('go', {}).get('gateway_r7') or {}).get('own_key_fixture'):
                valid = (
                    held.get('byok_serving_refusal') is True
                    and held.get('stored_byok_active') is True
                    and held.get('admission_posts') == 0
                )
            else:
                valid = (
                    held.get('producer_released') is True
                    and held.get('admission_posts') == 2
                    and held.get('lost_response_recovered') is True
                    and bool(held.get('binding'))
                    and (
                        case['name'] in {'worker-missing-row-fence', 'unreadable-ciphertext-dead-letters'}
                        or held.get('guarded_acknowledgement') is True
                    )
                    and (not case['name'].startswith('erase-') or held.get('wipe_confirmed') is True)
                )
            if not valid:
                violations.append({'case': case['name'], 'side': 'go', 'problem': 'incomplete_serving_admission'})
        for side, actual in paths.items():
            if actual != expected[side]:
                violations.append({'case': case['name'], 'side': side, 'problem': 'entrypoint_mismatch'})
            for entrypoint in actual:
                if entrypoint in contract['shortcuts'] and not contract['approved_shortcuts'].get(entrypoint):
                    violations.append(
                        {
                            'case': case['name'],
                            'side': side,
                            'problem': 'unapproved_shortcut',
                            'entrypoint': entrypoint,
                        }
                    )
    report['entrypoint_rule'] = contract['rule']
    report['entrypoint_violations'] = violations
    report['entrypoint_audit'] = 'fail' if violations else 'pass'
    if violations:
        report['status'] = 'invalid'


def gateway_report(observations, contract):
    rows = []
    for case in observations:
        row = {'case': case['name'], 'assignment': case['assignment'], 'errors': dict(case['errors'])}
        for side in ('python', 'go'):
            side_observation = case.get(side, {})
            evidence = side_observation.get('gateway_r7')
            row[side] = evidence
            if not evidence or not evidence['accounting_drained']:
                row['errors'].setdefault(side, 'IncompleteGatewayAccounting')
            elif not (
                attributed(case[side].get('firestore_read_sources', []), evidence['finalization_operations']['reads'])
                and attributed(evidence.get('gateway_read_sources', []), evidence['gateway_operations']['reads'])
            ):
                row['errors'].setdefault(side, 'UnexplainedFirestoreRead')
            elif not evidence['own_key_fixture']:
                managed_notes = sum(
                    call['feature'] == 'conv-structure' and not call['embedding']
                    for call in case[side].get('provider_token_calls', [])
                )
                if evidence['v2_notes_posts'] != managed_notes:
                    row['errors'].setdefault(side, 'IncompleteV2NotesCoverage')
            if evidence:
                row[side] = evidence | {
                    'serving_operations': {
                        key: evidence['finalization_operations'][key]
                        + evidence['gateway_operations'][key]
                        + (case['assignment'][side].get(key, 0) if side == 'python' else 0)
                        for key in ('reads', 'writes', 'deletes')
                    }
                }
        if all(row[side] and row[side]['accounting_drained'] for side in ('python', 'go')):

            def operations(side):
                return sum(row[side]['serving_operations'].values())

            row['go_operation_increase'] = operations('go') - operations('python')
            row['go_provider_call_increase'] = (
                row['go']['upstream_provider_calls'] - row['python']['upstream_provider_calls']
            )
            row['status'] = (
                'fail' if row['go_operation_increase'] > 0 or row['go_provider_call_increase'] > 0 else 'pass'
            )
        row['measurement_status'] = 'execution_error' if case['errors'] else row.get('status', 'execution_error')
        if row['errors']:
            row['status'] = 'execution_error'
        rows.append(row)

    report = {
        'case_count': len(rows),
        'rule': 'Go total Firestore operations and upstream provider calls must each be at most Python per case',
        'status': (
            'invalid'
            if any(row['errors'] for row in rows)
            else 'blocked' if any(row['status'] == 'fail' for row in rows) else 'pass'
        ),
        'measurement_status': (
            'invalid'
            if any(row['measurement_status'] == 'execution_error' for row in rows)
            else 'blocked' if any(row['measurement_status'] == 'fail' for row in rows) else 'pass'
        ),
        'cases': rows,
    }
    report['totals'] = {
        side: {
            key: sum(row[side]['serving_operations'][key] for row in rows if row[side])
            for key in ('reads', 'writes', 'deletes')
        }
        | {'upstream_provider_calls': sum(row[side]['upstream_provider_calls'] for row in rows if row[side])}
        for side in ('python', 'go')
    }
    audit_entrypoints(report, observations, contract)
    report['byok_serving_refusals'] = sum(row['held_assignment'].get('byok_serving_refusal') is True for row in rows)
    report['qualifying'] = False
    report['complete_pairs'] = sum(
        not case['errors'] and all(row[side] and row[side]['accounting_drained'] for side in ('python', 'go'))
        for case, row in zip(observations, rows, strict=True)
    )
    return report
