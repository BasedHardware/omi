"""Issue signed Pro invitations, preserve ordinary sign-in and verify new accounts."""

import time
from urllib.parse import unquote_to_bytes

import firebase_admin.auth
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ValidationError
from starlette.routing import Match
from starlette.types import Scope

from config import pro_referral as program
from utils import referrals
from utils.other import endpoints as auth


class ReferralRoute(APIRoute):
    def matches(self, scope: Scope) -> tuple[Match, Scope]:
        # Match main's missing route before FastAPI parses the body or resolves auth.
        match, child = super().matches(scope)
        if self.endpoint is capture_referral:
            return match, child
        # A partial match answers 405 and a trailing slash, plain or encoded, answers 307. Main has neither.
        slash = unquote_to_bytes(scope.get('raw_path', b'')).endswith(b'/')
        if match != Match.FULL or slash or not program.qa_pair():
            return Match.NONE, {}
        return match, child


router = APIRouter(tags=['referrals'], route_class=ReferralRoute, include_in_schema=False)


class ReferralLinkResponse(BaseModel):
    referral_url: str


class ReferralClaimRequest(BaseModel):
    code: str


class ReferralClaimResponse(BaseModel):
    claimed: bool
    trial_days: int


def _available(request: Request, _scope=Depends(auth.request_read_scope)) -> str:
    # Check membership before routing, registration or account recovery can write.
    try:
        uid = auth.get_current_user_uid_for_deletion_status(
            authorization=request.headers.get('authorization', ''), request=request, _read_scope=_scope
        )
    except (HTTPException, ValueError, firebase_admin.auth.CertificateFetchError):
        raise HTTPException(status_code=404) from None
    if not program.enabled(uid):
        raise HTTPException(status_code=404)
    return auth.enforce_readonly_access(uid, request)


@router.get('/v1/users/me/referral')
async def get_referral_link(uid: str = Depends(_available)) -> ReferralLinkResponse:
    try:
        code = referrals.signed_code(uid)
    except ValueError as error:
        raise HTTPException(status_code=503, detail='Referral unavailable') from error
    await referrals.reconcile(uid)
    return ReferralLinkResponse(referral_url=f'https://h.omi.me/r/{code}')


@router.get('/r/{code}', response_class=RedirectResponse, status_code=302, include_in_schema=False)
def capture_referral(code: str) -> RedirectResponse:
    uid = referrals.resolve(code) if program.qa_pair() else None
    if not uid:
        return RedirectResponse('https://app.omi.me/login', status_code=302)
    referrals.track(uid, 'Referral Link Opened')
    return RedirectResponse(
        f'https://app.omi.me/login?referral_code={code}', status_code=302, headers={'Cache-Control': 'no-store'}
    )


async def _claim_body(request: Request) -> ReferralClaimRequest:
    # FastAPI would parse a declared body before resolving the QA dependency, even for invalid JSON.
    media_type = request.headers.get('content-type', '').partition(';')[0].strip().lower()
    if media_type != 'application/json' and not (
        media_type.startswith('application/') and media_type.endswith('+json')
    ):
        raise HTTPException(status_code=422, detail='Invalid referral claim')
    try:
        return ReferralClaimRequest.model_validate_json(await request.body())
    except ValidationError:
        raise HTTPException(status_code=422, detail='Invalid referral claim') from None


@router.post('/v1/users/me/referral/claim')
def claim_referral(
    uid: str = Depends(_available), body: ReferralClaimRequest = Depends(_claim_body)
) -> ReferralClaimResponse:
    inviter = referrals.resolve(body.code)
    if not inviter:
        raise HTTPException(status_code=404, detail='Referral unavailable')
    account = firebase_admin.auth.get_user(uid)
    created = account.user_metadata.creation_timestamp
    eligible = (
        uid != inviter
        and referrals.verified(account)
        and created is not None
        and 0 <= time.time() - created / 1000 < 86400
    )
    claimed = bool(eligible) and referrals.apply(uid, inviter=inviter)
    return ReferralClaimResponse(claimed=claimed, trial_days=program.DAYS if claimed else 0)
