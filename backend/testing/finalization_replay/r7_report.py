"""The serving R7 outcome and cost report plus the independent assignment meter."""

from testing.finalization_replay.read_sources import attributed
from testing.finalization_replay.r7_assignment import PRIVACY_COUNTERS, memo_rotation, privacy_operations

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
        case = {
            **python,
            **go,
            'errors': {**python['errors'], **go['errors']},
            'assignment': {side: assignment[side] for side in ('python', 'go')},
        }
        case['privacy_document'] = align_privacy_boundary(case)
        paired.append(case)
    return paired


def assignment_index_report(observations):
    """Compare frozen Python assignment with the continuous Go serving assignment."""
    cases = []
    for case in observations:
        python = case['assignment']['python']['assignment_index']
        go = (case.get('go', {}).get('held_assignment') or {}).get('assignment_index')
        go_documents = go or {}
        differing_keys = sorted(
            key for key in python.keys() | go_documents.keys() if python.get(key) != go_documents.get(key)
        )
        cases.append(
            {
                'case': case['name'],
                'python': python,
                'go': go,
                'differing_keys': differing_keys,
                'match': bool(python.get('recent')) and len(python) > 1 and not differing_keys,
            }
        )
    return {'matched_cases': sum(case['match'] for case in cases), 'cases': cases}


def align_privacy_boundary(case):
    """Give the privacy subtotal the same phase set as the serving total."""
    checkpoints = {}
    for side in ('python', 'go'):
        if side not in case:
            continue
        observation = case[side]
        assignment = case['assignment'][side]
        views = {'final': observation}
        if before := observation.get('before_erasure'):
            views['before_erasure'] = before
        for checkpoint, view in views.items():
            cost = view['cost']
            operations = cost['firestore_operations']
            old = privacy_operations(operations)
            if side == 'python':
                # Frozen Python's lifecycle begins after seeding. Go already
                # measures its real assignment inside the continuous lifecycle.
                operations = operations | {
                    counter: old[operation] + assignment['privacy_operations'][operation]
                    for operation, counter in PRIVACY_COUNTERS.items()
                }
                adjusted = view | {'cost': cost | {'firestore_operations': operations}}
                if checkpoint == 'final':
                    case[side] = adjusted
                else:
                    case[side]['before_erasure'] = adjusted
            checkpoints.setdefault(checkpoint, {})[side] = {'old': old, 'new': privacy_operations(operations)}
        if side == 'python' and (memo := observation.get('batch_pipeline_privacy')):
            checkpoints.setdefault('memo_witness', {})[side] = {
                'assignment_phase': assignment['memo_rotations_observed'],
                'lifecycle_phase': memo_rotation(memo['seed'], memo['final']),
            }
        if side == 'go' and (witness := observation.get('privacy_memo_witness')):
            checkpoints.setdefault('memo_witness', {})[side] = witness
    return checkpoints


def audit_entrypoints(report, observations, contract):
    """Keep measurements visible while refusing to certify unapproved seams."""
    violations = []
    for case, report_case in zip(observations, report['cases'], strict=True):
        expected = contract['overrides'].get(case['name'], contract['default'])
        paths = {side: case.get(side, {}).get('replay_entrypoints', []) for side in ('go', 'python')}
        report_case['entrypoints'] = paths
        held = case.get('go', {}).get('held_assignment') or {}
        report_case['held_assignment'] = {key: value for key, value in held.items() if key != 'assignment_index'}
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
        if privacy := case.get('privacy_document'):
            row['privacy_document'] = privacy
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
            go_observation = case['go']
            erased = go_observation.get('before_erasure') is not None
            refused = (
                bool(row['go']['own_key_fixture'])
                or go_observation.get('status') in {'fenced', 'refused', 'erased'}
            )
            happy = case['python'].get('status') == go_observation.get('status') == 'completed'
            row['included_in_operation_budget'] = (
                not refused and not erased and go_observation.get('status') in {'completed', 'discarded'}
            )
            provider_pass = (
                row['go']['upstream_provider_calls'] == row['python']['upstream_provider_calls'] == 0
                if refused
                else row['go_provider_call_increase'] == 0
                if happy
                else row['go_provider_call_increase'] <= 0
            )
            if erased:
                activity = (go_observation.get('go_evidence') or {}).get('post_erasure')
                row['post_erasure_activity'] = activity
                provider_pass = provider_pass and activity == {'writes': 0, 'provider_calls': 0}
            row['status'] = 'pass' if provider_pass else 'fail'
        row['measurement_status'] = 'execution_error' if case['errors'] else row.get('status', 'execution_error')
        if row['errors']:
            row['status'] = 'execution_error'
        rows.append(row)

    budget_rows = [row for row in rows if row.get('included_in_operation_budget')]
    budget = {
        side: sum(sum(row[side]['serving_operations'].values()) for row in budget_rows)
        for side in ('python', 'go')
    }
    budget_exceeded = budget['go'] > budget['python']
    if not budget_rows:
        budget_status = 'invalid'
    else:
        budget_status = 'blocked' if budget_exceeded else 'pass'

    report = {
        'case_count': len(rows),
        'rule': 'Aggregate normal-path Firestore operations and per-case provider and erasure outcomes',
        'operation_budget': {
            'status': budget_status,
            'units': len(budget_rows),
            'python_total': budget['python'],
            'go_total': budget['go'],
        },
        'status': (
            'invalid'
            if not budget_rows or any(row['errors'] for row in rows)
            else 'blocked' if budget_exceeded or any(row['status'] == 'fail' for row in rows) else 'pass'
        ),
        'measurement_status': (
            'invalid'
            if not budget_rows or any(row['measurement_status'] == 'execution_error' for row in rows)
            else 'blocked' if budget_exceeded or any(row['measurement_status'] == 'fail' for row in rows) else 'pass'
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
