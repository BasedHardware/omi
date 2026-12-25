"""Server-assigned experiment arms for a signed-in client (see utils.flag_experiments)."""

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from utils import flag_experiments
from utils.other.endpoints import get_current_user_uid

router = APIRouter()


class ExperimentAssignmentsRequest(BaseModel):
    keys: list[str] = Field(
        max_length=flag_experiments.MAX_KEYS,
        description='The experiment keys this build can show. Only these are assigned.',
    )


class ExperimentAssignment(BaseModel):
    key: str
    arm: str
    payload_json: str | None = Field(default=None, description='JSON-encoded payload of the arm, when it has one')


class ExperimentAssignmentsResponse(BaseModel):
    assignments: list[ExperimentAssignment] = Field(
        description='Only experiments the caller is in. An absent key keeps the build\'s default.'
    )


@router.post('/v1/experiments/assignments', response_model=ExperimentAssignmentsResponse)
def experiment_assignments(
    body: ExperimentAssignmentsRequest,
    request: Request,
    uid: str = Depends(get_current_user_uid),
) -> ExperimentAssignmentsResponse:
    """Asked by a build for the experiments it can show. The first answer for an account assigns
    its arm, stores it and records the exposure; later answers return the stored arm."""
    # The flag route's rule: exactly one header, or the platform and build are unknown.
    platforms = request.headers.getlist('X-App-Platform')
    builds = request.headers.getlist('X-App-Build')
    found = flag_experiments.assignments(
        uid,
        body.keys,
        platform=platforms[0] if len(platforms) == 1 else None,
        build=builds[0] if len(builds) == 1 else None,
    )
    return ExperimentAssignmentsResponse(
        assignments=[ExperimentAssignment(key=a.key, arm=a.arm, payload_json=a.payload) for a in found]
    )
