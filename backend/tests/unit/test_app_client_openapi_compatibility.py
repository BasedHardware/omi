from __future__ import annotations

import copy
import json
from pathlib import Path

import yaml

from scripts import check_app_client_openapi_compatibility as checker_module

ROOT = Path(__file__).resolve().parents[3]
OPENAPI_CONTRACT_RECOVERY_DEADLINE_SECONDS = 480


def openapi_contract_checkout_recovery_gaps(text: str) -> list[str]:
    """Reasons the OpenAPI Contract full-history checkout can red a clean commit during an outage."""
    gaps: list[str] = []
    document = yaml.safe_load(text)
    jobs = document.get('jobs', {}) if isinstance(document, dict) else {}
    job = jobs.get('openapi-contract')
    if not isinstance(job, dict):
        return ['openapi-contract has no openapi-contract job']
    ceiling = job.get('timeout-minutes')
    if not isinstance(ceiling, int) or ceiling < 30:
        gaps.append('openapi-contract job ceiling cannot admit checkout, recovery and checks')
    steps = job.get('steps', [])
    checkouts = [index for index, step in enumerate(steps) if str(step.get('uses', '')).startswith('actions/checkout@')]
    if len(checkouts) != 1:
        return gaps + ['openapi-contract must have exactly one checkout']
    index = checkouts[0]
    checkout = steps[index]
    options = checkout.get('with', {})
    if str(options.get('fetch-depth')) != '0':
        gaps.append('checkout no longer fetches the full history the base-ref compatibility checks need')
    if checkout.get('id') != 'checkout':
        gaps.append('checkout has no id for the recovery to test')
    if checkout.get('continue-on-error') is not True:
        gaps.append('checkout aborts the job before the recovery can run')
    if checkout.get('timeout-minutes') != 10:
        gaps.append('checkout lacks the bounded 10-minute ceiling')
    recovery = steps[index + 1] if index + 1 < len(steps) else {}
    if not isinstance(recovery, dict) or recovery.get('name') != 'Recover checkout after a truncated fetch':
        return gaps + ['checkout is not followed by a recovery step']
    if recovery.get('if') != "steps.checkout.outcome == 'failure'":
        gaps.append('recovery is not gated on the failed checkout')
    if recovery.get('shell') != 'bash':
        gaps.append('recovery must run in bash')
    if recovery.get('timeout-minutes') != 10:
        gaps.append('recovery lacks its bounded 10-minute ceiling')
    env = recovery.get('env', {})
    expected_ref = options.get('ref', '${{ github.sha }}')
    if env.get('TARGET_SHA') != expected_ref:
        gaps.append('recovery fetches a different commit than the checkout')
    script = str(recovery.get('run', ''))
    for needed, reason in (
        (
            f'retry_deadline=$(( SECONDS + {OPENAPI_CONTRACT_RECOVERY_DEADLINE_SECONDS} ))',
            'has no wall-clock retry deadline',
        ),
        ('while :; do', 'does not loop until the deadline'),
        ('remaining=$(( retry_deadline - SECONDS ))', 'never enforces the retry deadline'),
        ('sleep_for=$(( remaining / 2 ))', 'can sleep its remaining budget away'),
        (
            "'+refs/heads/*:refs/remotes/origin/*'",
            'does not restore the branch heads the base-ref compatibility checks need',
        ),
        ('git checkout --progress --force "$TARGET_SHA"', 'does not re-checkout the target'),
        ('git diff --quiet HEAD --', 'drops the tree-completeness gate'),
    ):
        if needed not in script:
            gaps.append(f'recovery {reason}')
    if '--depth=1' in script:
        gaps.append('full-history recovery re-fetches at depth 1')
    if ('--filter=blob:none' in script) != (options.get('filter') == 'blob:none'):
        gaps.append('recovery and checkout disagree on the blobless filter')
    if not script.strip() or script.strip().splitlines()[-1].strip() != 'exit 1':
        gaps.append('recovery does not fail the job when exhausted')
    return gaps


def load_checker():
    return checker_module


def contract() -> dict:
    return {
        'openapi': '3.1.0',
        'paths': {
            '/v1/goals': {
                'post': {
                    'parameters': [
                        {
                            'name': 'dry_run',
                            'in': 'query',
                            'required': False,
                            'schema': {'type': 'boolean'},
                        }
                    ],
                    'requestBody': {
                        'required': True,
                        'content': {'application/json': {'schema': {'$ref': '#/components/schemas/GoalCreate'}}},
                    },
                    'responses': {
                        '200': {
                            'content': {'application/json': {'schema': {'$ref': '#/components/schemas/GoalResponse'}}}
                        }
                    },
                }
            },
            '/v3/memories/{memory_id}': {
                'patch': {
                    'parameters': [
                        {
                            'name': 'memory_id',
                            'in': 'path',
                            'required': True,
                            'schema': {'type': 'string'},
                        },
                        {
                            'name': 'value',
                            'in': 'query',
                            'required': True,
                            'schema': {'type': 'string'},
                        },
                    ],
                    'responses': {'200': {'content': {'application/json': {'schema': {'type': 'object'}}}}},
                }
            },
        },
        'components': {
            'schemas': {
                'GoalCreate': {
                    'type': 'object',
                    'additionalProperties': False,
                    'properties': {
                        'title': {'type': 'string'},
                        'description': {'type': 'string'},
                        'source': {
                            'type': 'string',
                            'enum': ['user', 'ai', 'onboarding_typed'],
                        },
                    },
                    'required': ['title'],
                },
                'GoalResponse': {
                    'type': 'object',
                    'additionalProperties': False,
                    'properties': {
                        'id': {'type': 'string'},
                        'status': {'type': 'string', 'enum': ['active', 'done']},
                        'note': {'anyOf': [{'type': 'string'}, {'type': 'null'}]},
                    },
                    'required': ['id', 'status'],
                },
            }
        },
    }


def messages(checker, base: dict, head: dict) -> list[str]:
    return [str(issue) for issue in checker.compare_specs(base, head)]


def test_identical_contract_is_compatible():
    checker = load_checker()
    base = contract()

    assert checker.compare_specs(base, copy.deepcopy(base)) == []


def test_additive_endpoint_optional_request_property_and_response_property_are_compatible():
    checker = load_checker()
    base = contract()
    head = copy.deepcopy(base)
    head['paths']['/v1/new'] = {'get': {'responses': {'200': {'description': 'ok'}}}}
    head['components']['schemas']['GoalCreate']['properties']['client_note'] = {'type': 'string'}
    head['components']['schemas']['GoalCreate']['properties']['source']['enum'].append('imported')
    head['components']['schemas']['GoalResponse']['properties']['future_field'] = {'type': 'string'}
    head['components']['schemas']['GoalResponse']['properties']['status']['enum'] = ['active']

    assert checker.compare_specs(base, head) == []


def test_deliberately_removed_endpoints_are_allowed_but_only_those():
    checker = load_checker()
    base = contract()
    base['paths']['/v1/agent/keepalive'] = {
        'post': {'responses': {'200': {'content': {'application/json': {'schema': {'type': 'object'}}}}}}
    }
    head = copy.deepcopy(base)
    del head['paths']['/v1/agent/keepalive']

    assert checker.compare_specs(base, head) == []

    head_unknown = copy.deepcopy(base)
    del head_unknown['paths']['/v1/goals']

    failures = [str(issue) for issue in checker.compare_specs(base, head_unknown)]
    assert any('paths./v1/goals: released endpoint was removed' in item for item in failures)


def test_released_query_parameter_cannot_move_to_body():
    checker = load_checker()
    base = contract()
    head = copy.deepcopy(base)
    operation = head['paths']['/v3/memories/{memory_id}']['patch']
    operation['parameters'] = [parameter for parameter in operation['parameters'] if parameter['name'] != 'value']
    operation['requestBody'] = {
        'required': True,
        'content': {'application/json': {'schema': {'type': 'object', 'properties': {'value': {'type': 'string'}}}}},
    }

    failures = messages(checker, base, head)

    assert any('parameters.query.value: released request parameter was removed or moved' in item for item in failures)


def test_released_goal_properties_and_enum_values_cannot_disappear():
    checker = load_checker()
    base = contract()
    head = copy.deepcopy(base)
    goal = head['components']['schemas']['GoalCreate']
    del goal['properties']['description']
    goal['properties']['source']['enum'] = ['user']

    failures = messages(checker, base, head)

    assert any('properties.description: released request property was removed' in item for item in failures)
    assert any(
        "properties.source.enum: value(s) ['ai', 'onboarding_typed'] are no longer accepted" in item
        for item in failures
    )


def test_removed_declared_request_property_is_accepted_by_open_additional_properties():
    checker = load_checker()
    base = contract()
    head = copy.deepcopy(base)
    goal = head['components']['schemas']['GoalCreate']
    del goal['properties']['description']
    goal['additionalProperties'] = True

    assert checker.compare_specs(base, head) == []


def test_removed_declared_request_property_must_match_typed_additional_properties():
    checker = load_checker()
    base = contract()
    head = copy.deepcopy(base)
    goal = head['components']['schemas']['GoalCreate']
    del goal['properties']['description']
    goal['additionalProperties'] = {'type': 'integer'}

    failures = messages(checker, base, head)

    assert any('properties.description.type: request no longer supports type(s): string' in item for item in failures)


def test_new_required_request_property_is_breaking_but_optional_is_not():
    checker = load_checker()
    base = contract()
    head = copy.deepcopy(base)
    goal = head['components']['schemas']['GoalCreate']
    goal['properties']['tenant'] = {'type': 'string'}
    assert checker.compare_specs(base, head) == []

    goal['required'].append('tenant')
    assert any('properties.tenant: new required request property' in item for item in messages(checker, base, head))


def test_nullable_request_broadening_is_compatible_but_nullable_response_is_not():
    checker = load_checker()
    base = contract()
    head = copy.deepcopy(base)
    head['components']['schemas']['GoalCreate']['properties']['title'] = {
        'anyOf': [{'type': 'string'}, {'type': 'null'}]
    }
    assert checker.compare_specs(base, head) == []

    head['components']['schemas']['GoalResponse']['properties']['id'] = {
        'anyOf': [{'type': 'string'}, {'type': 'null'}]
    }
    assert any(
        'new response union branch has no compatible counterpart' in item for item in messages(checker, base, head)
    )


def test_response_required_property_and_new_enum_value_are_breaking():
    checker = load_checker()
    base = contract()
    head = copy.deepcopy(base)
    response = head['components']['schemas']['GoalResponse']
    response['required'].remove('id')
    response['properties']['status']['enum'].append('paused')

    failures = messages(checker, base, head)

    assert any(
        'properties.id: required released response property is no longer guaranteed' in item for item in failures
    )
    assert any("properties.status.enum: value(s) ['paused'] are not decodable" in item for item in failures)


def test_new_success_status_requires_released_wildcard_or_default_coverage():
    checker = load_checker()
    base = contract()
    head = copy.deepcopy(base)
    head['paths']['/v1/goals']['post']['responses']['201'] = copy.deepcopy(
        head['paths']['/v1/goals']['post']['responses']['200']
    )

    assert any(
        'responses.201: new success response status is not modeled' in item for item in messages(checker, base, head)
    )

    wildcard_base = copy.deepcopy(base)
    responses = wildcard_base['paths']['/v1/goals']['post']['responses']
    responses['2XX'] = responses.pop('200')
    assert checker.compare_specs(wildcard_base, head) == []

    default_base = copy.deepcopy(base)
    responses = default_base['paths']['/v1/goals']['post']['responses']
    responses['default'] = copy.deepcopy(responses['200'])
    assert checker.compare_specs(default_base, head) == []


def test_removing_success_status_is_response_narrowing_and_compatible():
    checker = load_checker()
    base = contract()
    base['paths']['/v1/goals']['post']['responses']['201'] = copy.deepcopy(
        base['paths']['/v1/goals']['post']['responses']['200']
    )
    head = copy.deepcopy(base)
    del head['paths']['/v1/goals']['post']['responses']['201']

    assert checker.compare_specs(base, head) == []


def test_recorded_released_status_restoration_is_allowed(monkeypatch):
    """A recorded restoration lets a lost released status come back; nothing else.

    The merge-base baseline can itself carry a spec-only regression (a status
    removed from the spec while released clients still require it). The record
    — and only the record — re-allows restoring exactly that (route, method,
    status) triple.
    """
    checker = load_checker()
    base = contract()
    base['paths']['/v1/conversations/{conversation_id}'] = {
        'delete': {'responses': {'200': {'content': {'application/json': {'schema': {'type': 'object'}}}}}}
    }
    head = copy.deepcopy(base)
    head['paths']['/v1/conversations/{conversation_id}']['delete']['responses'] = {'204': {'description': 'No Content'}}

    monkeypatch.setattr(checker_module, 'RELEASED_STATUS_RESTORES', frozenset())
    assert any(
        'responses.204: new success response status is not modeled' in item for item in messages(checker, base, head)
    )

    monkeypatch.setattr(
        checker_module,
        'RELEASED_STATUS_RESTORES',
        frozenset({('/v1/conversations/{conversation_id}', 'delete', '204')}),
    )
    assert checker.compare_specs(base, head) == []


def test_released_status_restoration_record_is_narrow():
    """An unrecorded operation cannot borrow a restoration record's allowance."""
    checker = load_checker()
    base = contract()
    head = copy.deepcopy(base)
    head['paths']['/v1/goals']['post']['responses']['204'] = {'description': 'No Content'}

    assert any(
        'responses.204: new success response status is not modeled' in item for item in messages(checker, base, head)
    )
    assert ('/v1/conversations/{conversation_id}', 'delete', '204') in checker_module.RELEASED_STATUS_RESTORES


def test_shadowed_operation_correction_is_pinned_to_the_exact_transition(monkeypatch):
    """A recorded shadowed-handler correction skips body/response drift only for the
    recorded base operationId -> head operationId + head contract digest; any other
    drift, an expired base, or a parameter change is still compared."""
    checker = load_checker()
    route = '/v1/conversations/{conversation_id}/action-items'
    path_param = {'name': 'conversation_id', 'in': 'path', 'required': True, 'schema': {'type': 'string'}}
    base = contract()
    base['paths'][route] = {
        'delete': {
            'operationId': 'shadowed',
            'parameters': [path_param],
            'responses': {
                '200': {
                    'content': {
                        'application/json': {
                            'schema': {
                                'type': 'object',
                                'properties': {'deleted_count': {'type': 'integer'}},
                                'required': ['deleted_count'],
                            }
                        }
                    }
                }
            },
        }
    }
    head = copy.deepcopy(base)
    head['components']['schemas']['DeleteRequest'] = {
        'type': 'object',
        'properties': {'description': {'type': 'string'}},
    }
    head['paths'][route]['delete'] = {
        'operationId': 'served',
        'parameters': [path_param],
        'requestBody': {
            'required': True,
            'content': {'application/json': {'schema': {'$ref': '#/components/schemas/DeleteRequest'}}},
        },
        'responses': {'200': {'content': {'application/json': {'schema': {'type': 'object'}}}}},
    }
    resolver = checker_module.LocalReferenceResolver(head, label='head')
    digest = checker_module.operation_contract_digest(resolver, head['paths'][route]['delete'])
    record = checker_module.ShadowedCorrection('shadowed', 'served', digest)
    monkeypatch.setattr(checker_module, 'SHADOWED_OPERATION_CORRECTIONS', {(route, 'delete'): record})
    assert checker.compare_specs(base, head) == []

    # Drift in the served contract beyond the recorded correction is compared again,
    # including drift inside a referenced component.
    drifted = copy.deepcopy(head)
    drifted['components']['schemas']['DeleteRequest']['required'] = ['description']
    assert any('requestBody' in item for item in messages(checker, base, drifted))

    # A different head operation does not borrow the record.
    renamed = copy.deepcopy(head)
    renamed['paths'][route]['delete']['operationId'] = 'other'
    assert any('requestBody' in item for item in messages(checker, base, renamed))

    # Once the corrected operation is the base, the record no longer applies.
    rebased = copy.deepcopy(base)
    rebased['paths'][route]['delete']['operationId'] = 'served'
    assert any('requestBody' in item for item in messages(checker, rebased, head))

    # Parameters are still compared under the correction.
    narrowed = copy.deepcopy(head)
    narrowed['paths'][route]['delete']['parameters'].append(
        {'name': 'confirm', 'in': 'query', 'required': True, 'schema': {'type': 'string'}}
    )
    assert messages(checker, base, narrowed)


def test_response_media_types_follow_response_direction():
    checker = load_checker()
    base = contract()
    head = copy.deepcopy(base)
    del head['paths']['/v1/goals']['post']['responses']['200']['content']['application/json']
    assert checker.compare_specs(base, head) == []

    head = copy.deepcopy(base)
    head['paths']['/v1/goals']['post']['responses']['200']['content']['text/plain'] = {'schema': {'type': 'string'}}
    assert any('new success response media type is not modeled' in item for item in messages(checker, base, head))


def test_oauth_scope_removal_is_compatible_but_added_scope_is_breaking():
    checker = load_checker()
    base = contract()
    base['paths']['/v1/goals']['post']['security'] = [{'oauth': ['goals:read', 'goals:write']}]
    head = copy.deepcopy(base)
    head['paths']['/v1/goals']['post']['security'] = [{'oauth': ['goals:read']}]

    assert checker.compare_specs(base, head) == []

    head['paths']['/v1/goals']['post']['security'] = [{'oauth': ['goals:read', 'goals:write', 'goals:admin']}]
    assert any('authentication alternative is no longer accepted' in item for item in messages(checker, base, head))


def test_public_security_cannot_become_authenticated_but_auth_can_be_removed():
    checker = load_checker()
    public_base = contract()
    public_base['paths']['/v1/goals']['post']['security'] = []
    authenticated_head = copy.deepcopy(public_base)
    authenticated_head['paths']['/v1/goals']['post']['security'] = [{'firebaseBearer': []}]

    assert any(
        'authentication alternative is no longer accepted' in item
        for item in messages(checker, public_base, authenticated_head)
    )

    authenticated_base = copy.deepcopy(authenticated_head)
    public_head = copy.deepcopy(authenticated_base)
    public_head['paths']['/v1/goals']['post']['security'] = []
    assert checker.compare_specs(authenticated_base, public_head) == []


def test_new_default_response_is_breaking_and_existing_default_is_compared():
    checker = load_checker()
    base = contract()
    head = copy.deepcopy(base)
    head['paths']['/v1/goals']['post']['responses']['default'] = copy.deepcopy(
        head['paths']['/v1/goals']['post']['responses']['200']
    )
    assert any(
        'responses.default: new default response is not modeled' in item for item in messages(checker, base, head)
    )

    base_with_default = copy.deepcopy(head)
    incompatible_head = copy.deepcopy(head)
    incompatible_head['components']['schemas']['GoalResponse']['properties']['id'] = {'type': 'integer'}
    assert any(
        'responses.default' in item and '.type:' in item
        for item in messages(checker, base_with_default, incompatible_head)
    )


def test_additional_properties_schema_transitions_are_directional():
    checker = load_checker()
    base = contract()
    base['components']['schemas']['GoalCreate']['additionalProperties'] = True
    head = copy.deepcopy(base)
    head['components']['schemas']['GoalCreate']['additionalProperties'] = {'type': 'string'}
    assert any('request additional properties became constrained' in item for item in messages(checker, base, head))

    typed_request_base = copy.deepcopy(head)
    unconstrained_request_head = copy.deepcopy(typed_request_base)
    unconstrained_request_head['components']['schemas']['GoalCreate']['additionalProperties'] = True
    assert checker.compare_specs(typed_request_base, unconstrained_request_head) == []

    typed_response_base = contract()
    typed_response_base['components']['schemas']['GoalResponse']['additionalProperties'] = {'type': 'string'}
    unconstrained_response_head = copy.deepcopy(typed_response_base)
    unconstrained_response_head['components']['schemas']['GoalResponse']['additionalProperties'] = True
    assert any(
        'response additional-property values became unconstrained' in item
        for item in messages(checker, typed_response_base, unconstrained_response_head)
    )

    unconstrained_response_base = contract()
    unconstrained_response_base['components']['schemas']['GoalResponse']['additionalProperties'] = True
    typed_response_head = copy.deepcopy(unconstrained_response_base)
    typed_response_head['components']['schemas']['GoalResponse']['additionalProperties'] = {'type': 'string'}
    assert checker.compare_specs(unconstrained_response_base, typed_response_head) == []


def test_array_item_schema_transitions_are_directional():
    checker = load_checker()
    typed_request_base = contract()
    typed_request_base['components']['schemas']['GoalCreate']['properties']['tags'] = {
        'type': 'array',
        'items': {'type': 'string'},
    }
    unconstrained_request_head = copy.deepcopy(typed_request_base)
    del unconstrained_request_head['components']['schemas']['GoalCreate']['properties']['tags']['items']
    assert checker.compare_specs(typed_request_base, unconstrained_request_head) == []

    unconstrained_request_base = copy.deepcopy(unconstrained_request_head)
    typed_request_head = copy.deepcopy(typed_request_base)
    assert any(
        'request array items became constrained' in item
        for item in messages(checker, unconstrained_request_base, typed_request_head)
    )

    unconstrained_response_base = contract()
    unconstrained_response_base['components']['schemas']['GoalResponse']['properties']['tags'] = {'type': 'array'}
    typed_response_head = copy.deepcopy(unconstrained_response_base)
    typed_response_head['components']['schemas']['GoalResponse']['properties']['tags']['items'] = {'type': 'string'}
    assert checker.compare_specs(unconstrained_response_base, typed_response_head) == []

    typed_response_base = copy.deepcopy(typed_response_head)
    unconstrained_response_head = copy.deepcopy(unconstrained_response_base)
    assert any(
        'response array items became unconstrained' in item
        for item in messages(checker, typed_response_base, unconstrained_response_head)
    )


def test_request_body_media_type_and_operation_cannot_be_removed():
    checker = load_checker()
    base = contract()
    head = copy.deepcopy(base)
    del head['paths']['/v1/goals']['post']['requestBody']['content']['application/json']
    del head['paths']['/v3/memories/{memory_id}']['patch']

    failures = messages(checker, base, head)

    assert any(
        'requestBody.content.application/json: released request media type was removed' in item for item in failures
    )
    assert any('/v3/memories/{memory_id}.patch: released operation was removed' in item for item in failures)


def test_changed_composed_schema_fails_conservatively_instead_of_being_ignored():
    checker = load_checker()
    base = contract()
    head = copy.deepcopy(base)
    old_note = base['components']['schemas']['GoalResponse']['properties']['note']['anyOf']
    head['components']['schemas']['GoalResponse']['properties']['note']['anyOf'] = [old_note[0]]

    # Removing null from a response is compatible. Adding a new response branch is not.
    assert checker.compare_specs(base, head) == []
    head['components']['schemas']['GoalResponse']['properties']['note']['anyOf'].append({'type': 'integer'})
    assert any(
        'new response union branch has no compatible counterpart' in item for item in messages(checker, base, head)
    )


def _storefront_contract(version: int, *, keep_display_name: bool) -> dict:
    properties: dict = {'schema_version': {'type': 'integer', 'const': version}}
    required = ['schema_version']
    if keep_display_name:
        properties['display_name'] = {'type': 'string'}
        required.append('display_name')
    return {
        'openapi': '3.1.0',
        'paths': {
            '/v2/payments/plans': {
                'get': {
                    'parameters': [
                        {'name': 'source', 'in': 'query', 'required': False, 'schema': {'type': 'string'}},
                    ],
                    'responses': {
                        '200': {
                            'content': {'application/json': {'schema': {'$ref': '#/components/schemas/Storefront'}}}
                        }
                    },
                }
            }
        },
        'components': {
            'schemas': {
                'Storefront': {'type': 'object', 'properties': properties, 'required': required},
            }
        },
    }


def test_unreleased_storefront_schema_v1_to_v2_skips_only_that_response_replacement():
    """Schema 1 never shipped. The exception must not cover requests or later response breaks."""
    checker = load_checker()
    base = _storefront_contract(1, keep_display_name=True)
    head = _storefront_contract(2, keep_display_name=False)

    assert checker.compare_specs(base, head) == []

    required_source = copy.deepcopy(head)
    required_source['paths']['/v2/payments/plans']['get']['parameters'][0]['required'] = True
    request_failures = messages(checker, base, required_source)
    assert any('optional request parameter became required' in item for item in request_failures)

    shipped = _storefront_contract(2, keep_display_name=True)
    later = _storefront_contract(2, keep_display_name=False)
    later_failures = messages(checker, shipped, later)
    assert any('display_name' in item and 'removed' in item for item in later_failures)

    other_base = copy.deepcopy(base)
    other_head = copy.deepcopy(head)
    other_base['paths']['/v1/other'] = copy.deepcopy(base['paths']['/v2/payments/plans'])
    other_head['paths']['/v1/other'] = copy.deepcopy(head['paths']['/v2/payments/plans'])
    other_failures = messages(checker, other_base, other_head)
    assert any(item.startswith('paths./v1/other.') for item in other_failures)
    assert not any(item.startswith('paths./v2/payments/plans.') for item in other_failures)


def test_cli_reports_precise_breaking_paths(tmp_path, capsys):
    checker = load_checker()
    base = contract()
    head = copy.deepcopy(base)
    del head['components']['schemas']['GoalCreate']['properties']['description']
    base_path = tmp_path / 'base.json'
    head_path = tmp_path / 'head.json'
    base_path.write_text(json.dumps(base), encoding='utf-8')
    head_path.write_text(json.dumps(head), encoding='utf-8')

    result = checker.main(['--base-spec', str(base_path), '--head-spec', str(head_path)])

    assert result == 1
    stderr = capsys.readouterr().err
    assert 'paths./v1/goals.post.requestBody.content.application/json.schema.properties.description' in stderr
    assert 'GoalCreate' not in stderr  # Report the affected HTTP surface, not an orphan component.


def test_compatibility_check_is_wired_in_ci_and_pre_push():
    workflow = (ROOT / '.github/workflows/openapi-contract.yml').read_text(encoding='utf-8')
    pre_push = (ROOT / 'scripts/pre-push').read_text(encoding='utf-8')

    assert 'fetch-depth: 0' in workflow
    assert 'check_app_client_openapi_compatibility.py --base-ref FETCH_HEAD' in workflow
    # The public Developer API is released to third parties too; breaks need a new version, not an edit.
    assert "--head-spec docs/api-reference/openapi.json --label 'Developer API'" in workflow
    assert 'backend/scripts/check_app_client_openapi_compatibility.py' in pre_push
    assert '--base-ref "$BASE_REMOTE_REF"' in pre_push

    backend_unit_start = pre_push.index('check_backend_unit_tests_if_needed()')
    backend_unit_end = pre_push.index('\n}\n', backend_unit_start)
    openapi_start = pre_push.index('check_openapi_contract_if_needed()')
    openapi_end = pre_push.index('\n}\n', openapi_start)
    backend_unit_body = pre_push[backend_unit_start:backend_unit_end]
    openapi_body = pre_push[openapi_start:openapi_end]

    assert 'check_app_client_openapi_compatibility.py' not in backend_unit_body
    assert 'check_app_client_openapi_compatibility.py' in openapi_body
    assert openapi_body.index('PRE_PUSH_SKIP_OPENAPI_CONTRACT') < openapi_body.index(
        'check_app_client_openapi_compatibility.py'
    )


def test_openapi_contract_full_history_checkout_retries_through_a_github_outage():
    """SCA-10317: OpenAPI Contract run 50377469658 attempt 2 died in its full-history checkout.

    Job 155423165450 failed with `RPC failed; curl 7 GnuTLS recv error (-110)`
    / `expected flush after ref listing`, then two `Failed to connect to
    github.com port 443` retries, while attempt 3 of the same commit passed.
    Job 155417947570 in run 50374975017 failed the same way in the same
    outage window. actions/checkout's three built-in attempts span only
    ~40s, and the fetch-depth 0 checkout had no recovery step, so a brief
    github.com outage redded a clean commit. The recovery must restore full
    branch history for the compatibility checks instead of retrying at a
    shallow depth.
    """
    text = (ROOT / '.github/workflows/openapi-contract.yml').read_text(encoding='utf-8')
    assert openapi_contract_checkout_recovery_gaps(text) == []
    for tamper, replacement in (
        ('timeout-minutes: 30', 'timeout-minutes: 15'),
        ('continue-on-error: true', 'continue-on-error: false'),
        ("if: steps.checkout.outcome == 'failure'", 'if: success()'),
        ('fetch-depth: 0', 'fetch-depth: 1'),
        (' --filter=blob:none', ''),
        ('TARGET_SHA: ${{ inputs.nightly_main_sha || github.sha }}', 'TARGET_SHA: ${{ github.ref }}'),
        (
            'retry_deadline=$(( SECONDS + 480 ))',
            'retry_deadline=$(( SECONDS + 60 ))',
        ),
        ('while :; do', 'for attempt in 1 2 3; do'),
        ('sleep_for=$(( remaining / 2 ))', 'sleep_for=$remaining'),
        ('git checkout --progress --force', 'git checkout'),
        ('git diff --quiet HEAD --', 'true'),
        ('exit 1', 'exit 0'),
    ):
        assert tamper in text, tamper
        assert openapi_contract_checkout_recovery_gaps(text.replace(tamper, replacement)), tamper


def test_pre_push_openapi_guard_is_limited_to_the_impacted_app_client_surface():
    """API models/routes need the released-client check, not every OpenAPI surface locally."""
    pre_push = (ROOT / 'scripts/pre-push').read_text(encoding='utf-8')
    openapi_start = pre_push.index('check_openapi_contract_if_needed()')
    openapi_end = pre_push.index('\n}\n', openapi_start)
    openapi_body = pre_push[openapi_start:openapi_end]

    assert 'backend/models/*.py' in openapi_body
    assert 'backend/routers/*.py' in openapi_body
    assert (
        'scripts/export_openapi.py --surface app-client --check ../docs/api-reference/app-client-openapi.json'
        in openapi_body
    )
    assert 'scripts/export_openapi.py --check ../docs/api-reference/openapi.json' not in openapi_body
    assert 'integration-public' not in openapi_body
