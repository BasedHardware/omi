import hmac
import logging
from typing import Optional
from fastapi import APIRouter, Cookie, HTTPException, Form
from pydantic import BaseModel, Field
import firebase_admin.auth
import httpx

from utils.apps import get_available_app_by_id
from utils.executors import critical_executor, db_executor, run_blocking
from utils.other.endpoints import enforce_account_deletion_http_access
from utils.webhook_delivery import DeliveryBlocked, DeliveryCheckUnavailable, check_delivery
from utils.http_client import safe_request_target, get_auth_client, get_pinned_delivery_client, UnsafeWebhookURLError
from utils.plugin_transport import plugin_transport, replace_query_params
from utils.request_validation import is_web_url
from database.redis_db import enable_app
from utils.apps import is_user_app_enabled, get_is_user_paid_app, is_tester
from models.app import App as AppModel
from models.app_access import requested_access

logger = logging.getLogger(__name__)

router = APIRouter(
    tags=["oauth"],
)


class OAuthTokenResponse(BaseModel):
    """OAuth token-exchange response for app integrations."""

    uid: str = Field(description='Authenticated user UID.')
    redirect_url: str = Field(description='URL to redirect the user back to the app.')
    state: Optional[str] = Field(
        default=None, description='Opaque state value passed through from the authorize request.'
    )


# Double-submit CSRF protection for the authorize -> token exchange: /authorize
# hands the browser the same random value two ways (an HttpOnly SameSite=Strict
# cookie it never has to read, and a value embedded directly in the page it
# loaded), and /token requires both to match. A cross-site page cannot forge
# this — it has no way to read or set the cookie for our origin, and
# SameSite=Strict keeps the cookie from being attached to a cross-site request
# in the first place. This closes the "state accepted but never validated
# server-side" gap without depending on the third-party app's own `state`
# handling, which Omi's server has no way to verify.
OAUTH_CSRF_COOKIE_NAME = 'omi_oauth_csrf'


def _setup_completed_from_payload(payload: object) -> bool:
    """Read `is_setup_completed` from a third-party setup_completed_url body.

    Mirrors `routers.apps._setup_completed_from_response`: the body is
    developer-controlled, so a JSON scalar or array is as likely as the documented
    object. Anything that is not an object carrying a truthy `is_setup_completed`
    means setup is not completed. A non-JSON body still raises ValueError out of
    `res.json()` and is answered with the 503 below.
    """
    return isinstance(payload, dict) and bool(payload.get('is_setup_completed', False))


@router.post("/v1/oauth/token", response_model=OAuthTokenResponse)
async def oauth_token(
    firebase_id_token: str = Form(...),
    app_id: str = Form(...),
    state: Optional[str] = Form(None),
    csrf_token: str = Form(...),
    oauth_csrf_cookie: Optional[str] = Cookie(default=None, alias=OAUTH_CSRF_COOKIE_NAME),
):
    if not oauth_csrf_cookie or not hmac.compare_digest(csrf_token, oauth_csrf_cookie):
        raise HTTPException(
            status_code=403,
            detail='This authorization request is invalid or expired. Please restart the connection from the app.',
        )
    try:
        decoded_token = await run_blocking(
            critical_executor,
            firebase_admin.auth.verify_id_token,
            firebase_id_token,
        )
        uid = decoded_token['uid']
    except firebase_admin.auth.InvalidIdTokenError as e:
        logger.warning(f"Invalid Firebase ID token: {e}")
        raise HTTPException(status_code=401, detail="Invalid Firebase ID token.")
    except Exception as e:
        logger.error(f"Error verifying Firebase ID token: {e}")
        raise HTTPException(status_code=401, detail="Error verifying Firebase ID token. Please re-authenticate.")

    await run_blocking(db_executor, enforce_account_deletion_http_access, uid)

    app = AppModel.deserialize_safe(await run_blocking(db_executor, get_available_app_by_id, app_id, uid, fresh=True))
    if not app:
        raise HTTPException(status_code=404, detail="App not found")

    if not app.external_integration or not is_web_url(app.external_integration.app_home_url):
        raise HTTPException(status_code=400, detail="App not configured for OAuth or app home URL not set")

    try:
        transport = plugin_transport(app.id)
    except ValueError:
        raise HTTPException(
            status_code=503, detail='This app connection is not configured correctly. Please try later.'
        )

    # Validate if the user has enabled this app, if not, try to enable it automatically
    if not await run_blocking(db_executor, is_user_app_enabled, uid, app_id):
        if app.private is not None:
            if app.private and app.uid != uid and not await run_blocking(db_executor, is_tester, uid):
                raise HTTPException(
                    status_code=403, detail="This app is private and you are not authorized to enable it."
                )

        # Check Setup completes
        if app.works_externally() and app.external_integration.setup_completed_url:
            try:
                setup_url = app.external_integration.setup_completed_url
                setup_url = (
                    transport.setup_url(setup_url, uid, 'status')
                    if transport
                    else replace_query_params(setup_url, uid=uid)
                )
                pinned_url, pin_kwargs = await run_blocking(db_executor, safe_request_target, setup_url)
                client = get_pinned_delivery_client() if transport else get_auth_client()
                await check_delivery(uid, event_type='app_setup')
                res = await client.get(
                    pinned_url,
                    headers=pin_kwargs['headers'],
                    extensions=pin_kwargs['extensions'],
                    follow_redirects=False,
                )
                res.raise_for_status()
                if not _setup_completed_from_payload(res.json()):
                    raise HTTPException(
                        status_code=400,
                        detail='App setup is not completed. Please complete app setup before authorizing.',
                    )
            except (DeliveryBlocked, DeliveryCheckUnavailable):
                raise HTTPException(
                    status_code=503, detail='App setup is temporarily unavailable. Please try again shortly.'
                ) from None
            except UnsafeWebhookURLError as e:
                logger.warning(f'Rejected setup_completed_url for app {app_id}: {e}')
                raise HTTPException(
                    status_code=400,
                    detail='This app is misconfigured (setup URL is not a public address). Please contact the app developer.',
                )
            except (httpx.HTTPStatusError, httpx.RequestError) as e:
                raise HTTPException(
                    status_code=503,
                    detail=f'Failed to verify app setup completion. Please try again later or contact support.',
                )
            except ValueError:
                raise HTTPException(
                    status_code=503,
                    detail='Could not verify app setup due to an invalid response from the app. Please contact app developer or support.',
                )

        # Check payment status
        if app.is_paid and not await run_blocking(db_executor, get_is_user_paid_app, app.id, uid):
            raise HTTPException(
                status_code=403, detail='This is a paid app. Please purchase the app before authorizing.'
            )

        try:
            counted = bool(
                app.approved
                and not app.private
                and app.uid != uid
                and not await run_blocking(db_executor, is_tester, uid)
            )
            access = requested_access(app.model_dump(mode='json'))
            await run_blocking(db_executor, enable_app, uid, app_id, counted, access)
        except Exception as e:
            raise HTTPException(
                status_code=500,
                detail=f"Could not automatically enable the app. Please try again or enable it manually.",
            )

    redirect_url = app.external_integration.app_home_url
    if transport:
        # A home page on the registered plugin needs a setup grant for this account.
        try:
            redirect_url = transport.launch_url(redirect_url, uid)
        except ValueError:
            raise HTTPException(
                status_code=503, detail='This app connection is not configured correctly. Please try later.'
            )

    return {"uid": uid, "redirect_url": redirect_url, "state": state}
