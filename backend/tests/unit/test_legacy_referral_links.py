"""Pin sign-in redirects for previously shared referral links."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers.legacy_referral_links import router


@pytest.mark.parametrize('code', ['ref1.payload.signature', 'ref2.payload.signature', 'malformed'])
def test_legacy_referral_link_redirects_to_sign_in(code):
    app = FastAPI()
    app.include_router(router)

    with TestClient(app) as client:
        response = client.get(f'/r/{code}', follow_redirects=False)

    assert response.status_code == 302
    assert response.headers['location'] == 'https://app.omi.me/login'
    assert 'set-cookie' not in response.headers
