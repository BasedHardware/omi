from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

import database.users as users_db
from utils.other import endpoints as auth
from utils.task_integrations_ops import close_http_client

router = APIRouter()


class TaskIntegrationStatus(BaseModel):
    """Non-secret projection safe for clients, support tooling, and OpenAPI."""

    model_config = {'extra': 'forbid'}

    app_key: str
    connected: bool

    # Where tasks go. Null means nothing is chosen, so an app that needs one cannot receive tasks.
    workspace_gid: Optional[str] = None
    project_gid: Optional[str] = None
    team_id: Optional[str] = None
    space_id: Optional[str] = None
    list_id: Optional[str] = None
    default_list_id: Optional[str] = None


DESTINATION_ID_FIELDS = tuple(
    name for name in TaskIntegrationStatus.model_fields if name not in ('app_key', 'connected')
)


def _task_integration_status(app_key: str, stored: Dict[str, Any]) -> TaskIntegrationStatus:
    ids = {name: stored.get(name) for name in DESTINATION_ID_FIELDS}
    return TaskIntegrationStatus(
        app_key=app_key,
        connected=bool(stored.get('connected')),
        **{name: value for name, value in ids.items() if value and isinstance(value, str)},
    )


class TaskIntegrationsResponse(BaseModel):
    """Response containing all task integrations"""

    integrations: Dict[str, TaskIntegrationStatus] = Field(description="Map of app_key to non-secret status")
    default_app: Optional[str] = Field(description="Default task integration app key")


class DefaultTaskIntegrationResponse(BaseModel):
    """Response for default task integration"""

    default_app: Optional[str] = Field(description="Default task integration app key")


@router.get("/v1/task-integrations", response_model=TaskIntegrationsResponse, tags=['task-integrations'])
def get_task_integrations(uid: str = Depends(auth.get_current_user_uid)):
    """Get all task integration connections for the current user."""
    stored_integrations = users_db.get_task_integrations(uid)
    integrations = {
        app_key: _task_integration_status(app_key, value)
        for app_key, value in stored_integrations.items()
        if isinstance(value, dict)
    }
    default_app = users_db.get_default_task_integration(uid)

    return TaskIntegrationsResponse(integrations=integrations, default_app=default_app)


@router.get("/v1/task-integrations/default", response_model=DefaultTaskIntegrationResponse, tags=['task-integrations'])
def get_default_task_integration(uid: str = Depends(auth.get_current_user_uid)):
    """Get the user's default task integration app."""
    default_app = users_db.get_default_task_integration(uid)
    return DefaultTaskIntegrationResponse(default_app=default_app)


@router.on_event("shutdown")
async def shutdown_http_client():
    """Cleanup HTTP client on app shutdown."""
    await close_http_client()
