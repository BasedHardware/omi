import json
import shutil
import subprocess
from pathlib import Path

import pytest
from jinja2 import Environment, FileSystemLoader

TEMPLATES = Environment(
    loader=FileSystemLoader(str(Path(__file__).resolve().parents[2] / "templates")),
    autoescape=True,
)


def _render_mcp_template() -> str:
    return _render_mcp_template_for_client("ChatGPT")


def _render_mcp_template_for_client(client_name: str) -> str:
    return TEMPLATES.get_template("mcp_oauth_authorize.html").render(
        client_name=client_name,
        permissions=[
            "Read your Omi memories",
            "Create, update, and delete your Omi action items",
        ],
        oauth_params={
            "response_type": "code",
            "client_id": "test-client",
            "redirect_uri": "https://chatgpt.com/connector/oauth/test",
            "resource": "https://api.omi.me/v1/mcp/sse",
            "scope": "memories.read action_items.write",
            "state": "state",
            "code_challenge": "challenge",
            "code_challenge_method": "S256",
        },
        firebase_config={
            "apiKey": "test-api-key",
            "authDomain": "test.firebaseapp.com",
            "projectId": "test-project",
        },
    )


def _render_oauth_authenticate_template() -> str:
    return TEMPLATES.get_template("oauth_authenticate.html").render(
        app_name="Test App",
        app_image=None,
        app_id="test-app",
        state="state",
        firebase_api_key="test-api-key",
        firebase_auth_domain="test.firebaseapp.com",
        firebase_project_id="test-project",
        permissions=[
            {"text": "Read your memories"},
        ],
    )


def test_mcp_oauth_template_uses_deterministic_email_password_sign_in():
    html = _render_mcp_template()

    assert 'id="email-sign-in-form"' in html
    assert 'id="email-input"' in html
    assert 'id="password-input"' in html
    assert "signInWithEmailAndPassword" in html
    assert "finishSignIn(result.user, true)" in html


def test_mcp_oauth_template_does_not_offer_firebaseui_email_signup_flow():
    html = _render_mcp_template()

    assert "firebase.auth.EmailAuthProvider.PROVIDER_ID" not in html
    assert "Create account" not in html


def test_mcp_oauth_social_sign_in_requires_explicit_consent_after_login():
    html = _render_mcp_template()

    assert 'id="consent-retry"' in html
    assert "finishSignIn(authResult.user, false)" in html
    assert "showConsentRetry()" in html


def test_mcp_oauth_template_still_renders_permissions_and_social_sign_in():
    html = _render_mcp_template()

    assert "Read your Omi memories" in html
    assert "Create, update, and delete your Omi action items" in html
    assert "firebase.auth.GoogleAuthProvider.PROVIDER_ID" in html
    assert "firebaseui-auth-container" in html


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
@pytest.mark.parametrize("platform", ["Win32", "iPhone"])
def test_mcp_oauth_starts_google_and_apple_sign_in_on_supported_browsers(platform):
    # Execute the deployed template's inline script and observe its FirebaseUI
    # configuration. The browser's platform must not hide a supported provider.
    inline_script = _render_mcp_template().split("<script>")[1].split("</script>")[0]
    harness = """
const { runInNewContext } = require('node:vm');
const auth = Object.assign(() => ({}), {GoogleAuthProvider: {PROVIDER_ID: 'google.com'}});
const context = {
  navigator: {platform: process.argv[1]},
  document: {getElementById: () => ({addEventListener() {}})},
  firebase: {initializeApp() {}, auth},
  firebaseui: {auth: {AuthUI: class {
    start(selector, options) {
      console.log(JSON.stringify({selector, providers: options.signInOptions}));
    }
  }}},
};
runInNewContext(require('node:fs').readFileSync(0, 'utf8'), context);
"""
    result = subprocess.run(
        ["node", "-e", harness, platform], input=inline_script, capture_output=True, text=True, timeout=10, check=True
    )
    assert json.loads(result.stdout) == {
        "selector": "#firebaseui-auth-container",
        "providers": ["google.com", "apple.com"],
    }


def test_oauth_pages_share_the_apple_icon_theme():
    theme = TEMPLATES.get_template("_oauth_shared_styles.html").render().strip()
    assert '[data-provider-id="apple.com"] .firebaseui-idp-icon' in theme
    assert "filter: var(--apple-icon-filter)" in theme
    assert theme in _render_mcp_template()
    assert theme in _render_oauth_authenticate_template()


def test_mcp_oauth_template_places_email_sign_in_below_social_options():
    html = _render_mcp_template()

    assert "or sign in with email" in html
    assert html.index('id="firebaseui-auth-container"') < html.index('id="email-sign-in-form"')


def test_mcp_oauth_template_uses_client_display_name():
    html = _render_mcp_template_for_client("Claude")

    assert "Connect Claude" in html
    assert "Claude</span> will be able to" in html
    assert '<strong dir="ltr">Claude</strong>' in html
    assert "ChatGPT will be able to" not in html


def test_mcp_oauth_template_escapes_client_display_name():
    html = _render_mcp_template_for_client("<script>alert(1)</script>")

    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "<script>alert(1)</script>" not in html


def test_app_oauth_template_uses_deterministic_email_password_sign_in():
    html = _render_oauth_authenticate_template()

    assert 'id="email-sign-in-form"' in html
    assert 'id="email-input"' in html
    assert 'id="password-input"' in html
    assert "signInWithEmailAndPassword" in html
    assert "firebase.auth.EmailAuthProvider.PROVIDER_ID" not in html
    assert "Create account" not in html


def test_app_oauth_template_offers_apple_sign_in_on_every_platform():
    html = _render_oauth_authenticate_template()

    assert "'apple.com'" in html
    assert "navigator.platform" not in html


def test_app_oauth_template_terms_and_privacy_links_are_distinct():
    html = _render_oauth_authenticate_template()

    assert 'href="https://www.omi.me/pages/terms-of-service">Terms of Service</a>' in html
    assert 'href="https://www.omi.me/pages/privacy">Privacy Policy</a>' in html
