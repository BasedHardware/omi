"""Reject non-finite goal metrics and developer API inputs."""

import math

import pytest
from pydantic import ValidationError

import routers.developer as developer
from database.goals import _metric_from_storage
from models.goal import GoalMetric, GoalType

NON_FINITE = [math.nan, math.inf, -math.inf]


@pytest.mark.parametrize('value', NON_FINITE)
def test_goal_metric_rejects_non_finite_values(value):
    with pytest.raises(ValidationError):
        GoalMetric(type=GoalType.numeric, current=value, target=10)
    with pytest.raises(ValidationError):
        GoalMetric(type=GoalType.numeric, current=0, target=value)


def test_stored_non_finite_metric_degrades_to_absent():
    # A row already corrupted before this fix must not project NaN back out; the existing
    # ValidationError backstop in _metric_from_storage now turns it into "no metric".
    assert _metric_from_storage({'metric': {'type': 'numeric', 'current': math.nan, 'target': 10}}) is None


def _progress_query_field(router, path):
    route = next(r for r in router.routes if getattr(r, 'path', None) == path and 'PATCH' in r.methods)
    return next(p for p in route.dependant.query_params if p.name == 'current_value')


@pytest.mark.parametrize('raw', ['nan', 'NaN', 'inf', '-inf', 'Infinity'])
def test_progress_query_param_rejects_non_finite(raw):
    path = '/v1/dev/user/goals/{goal_id}/progress'
    field = _progress_query_field(developer.router, path)
    _, errors = field.validate(raw, {}, loc=('query', 'current_value'))
    assert errors, f'{path} accepted current_value={raw}'
    value, errors = field.validate('4.5', {}, loc=('query', 'current_value'))
    assert not errors and value == 4.5


@pytest.mark.parametrize('model_name', ['CreateGoalRequest', 'UpdateGoalRequest'])
@pytest.mark.parametrize('value', NON_FINITE)
def test_developer_goal_request_models_reject_non_finite(model_name, value):
    model = getattr(developer, model_name)
    with pytest.raises(ValidationError):
        model.model_validate({'title': 'run', 'target_value': value})
