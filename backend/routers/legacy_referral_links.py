"""Send previously shared referral links to ordinary sign-in after retirement."""

from fastapi import APIRouter
from fastapi.responses import RedirectResponse

router = APIRouter()


@router.get('/r/{code}', response_class=RedirectResponse, status_code=302, deprecated=True, include_in_schema=False)
async def redirect_legacy_referral_link() -> RedirectResponse:
    return RedirectResponse('https://app.omi.me/login', status_code=302)
