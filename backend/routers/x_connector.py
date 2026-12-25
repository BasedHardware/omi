"""X (Twitter) connector routes: import an account's public posts by name.

  1. The client looks the typed name up with GET /v1/personas/twitter/profile and
     shows the account that was found.
  2. Once the person confirms it, POST /v1/x/sync?handle=<name> imports its public posts.

GET /v1/x/oauth-url only answers released desktop apps that still offer the retired sign-in.
"""

from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

import database.x_posts as x_posts_db
from utils import x_connector
from utils.other import endpoints as auth

router = APIRouter()

X_POST_KINDS = (x_posts_db.KIND_TWEET, x_posts_db.KIND_BOOKMARK, x_posts_db.KIND_LIKE)


class OAuthUrlResponse(BaseModel):
    success: bool
    auth_url: Optional[str] = None
    error: Optional[str] = None


class XConnectionStatusResponse(BaseModel):
    """X integration connection status for the current user."""

    success: bool = Field(description='Whether the request succeeded.')
    connected: bool = Field(description='Whether public posts are imported for the user.')
    handle: Optional[str] = Field(default=None, description='X handle, when connected.')
    post_count: int = Field(default=0, description='Number of synced posts.')
    memory_count: int = Field(default=0, description='Number of extracted memories.')
    syncing: bool = Field(default=False, description='Whether a sync is currently in progress.')
    last_synced_at: Optional[str] = Field(default=None, description='ISO timestamp of the last successful sync.')
    last_sync_source: Optional[str] = Field(default=None, description='Source of the last sync (rapidapi).')


class XSyncResponse(BaseModel):
    """Outcome of an X posts sync."""

    success: bool = Field(description='Whether the sync completed without error.')
    source: Optional[str] = Field(default=None, description='Sync source used (rapidapi).')
    new_posts: int = Field(default=0, description='Number of new posts stored.')
    memories_created: int = Field(default=0, description='Number of memories extracted from new posts.')
    error: Optional[str] = Field(
        default=None,
        description=(
            'Error code on failure '
            '(not_connected|invalid_handle|no_public_posts|fetch_failed|rapidapi_not_configured).'
        ),
    )


class XDisconnectResponse(BaseModel):
    """Ack for disconnecting the X integration."""

    success: bool = Field(description='Whether the disconnect succeeded.')


class XPostsResponse(BaseModel):
    """List of the user's synced X posts."""

    posts: List[Dict[str, Any]] = Field(description='Synced X posts, newest first.')


@router.get('/v1/x/oauth-url', response_model=OAuthUrlResponse, tags=['x'])
def x_oauth_url(uid: str = Depends(auth.get_current_user_uid)):
    # The one error released Mac and Windows apps turn into words; they open no browser and stop.
    return OAuthUrlResponse(success=False, error='x_oauth_not_configured')


@router.get('/v1/x/connection-status', tags=['x'], response_model=XConnectionStatusResponse)
def x_connection_status(uid: str = Depends(auth.get_current_user_uid)):
    return x_connector.connection_status(uid)


@router.get('/v1/x/posts', tags=['x'], response_model=XPostsResponse)
def list_x_posts(
    kind: Optional[str] = Query(None, description="Filter by kind: 'tweet', 'bookmark', or 'like'"),
    limit: int = Query(100, ge=1, le=500, description="Maximum number of posts to return"),
    uid: str = Depends(auth.get_current_user_uid),
):
    """List the user's synced X posts, newest first.

    The connector stores every synced post under the user's account and mines memories
    from them, but there was no endpoint to read the raw posts back. Supports an optional
    kind filter ('tweet', 'bookmark', 'like') and a bounded limit.
    """
    if kind is not None and kind not in X_POST_KINDS:
        raise HTTPException(status_code=400, detail="kind must be one of: tweet, bookmark, like")
    return {'posts': x_posts_db.get_x_posts(uid, limit=limit, kind=kind)}


@router.post('/v1/x/sync', tags=['x'], response_model=XSyncResponse)
async def x_sync(
    handle: Optional[str] = Query(None, description='The X name the user confirmed. Omit to re-read the saved one.'),
    uid: str = Depends(auth.get_current_user_uid),
):
    return await x_connector.sync_x_for_user(uid, handle=handle)


@router.post('/v1/x/disconnect', tags=['x'], response_model=XDisconnectResponse)
def x_disconnect(uid: str = Depends(auth.get_current_user_uid)):
    x_connector.disconnect(uid)
    return {'success': True}
