"""Behavior of the MCP OAuth consent page (templates/mcp_oauth_authorize.html).

Renders the template and executes its inline script in node against stand-ins for
the DOM, Firebase Auth, and FirebaseUI to verify that provider redirect failures,
closed popups, opaque redirect responses, and refused tokens surface actionable
errors instead of silently looping back into authorization.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from jinja2 import Environment, FileSystemLoader

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

TEMPLATES = Environment(
    loader=FileSystemLoader(str(Path(__file__).resolve().parents[2] / "templates")),
    autoescape=True,
)

HARNESS = """
const { createContext, runInContext } = require('node:vm');
const { html, scenario } = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const out = { requests: [], location: null, reloaded: false, starts: [], unhandled: null, passedOn: null };

const elements = {};
function element(id) {
  const listeners = {}, classes = new Set();
  return elements[id] ??= {
    id, value: '', textContent: '', hidden: false, disabled: false, style: {}, childElementCount: 0, listeners,
    addEventListener(type, fn) { listeners[type] = fn; },
    classList: {
      add: name => classes.add(name),
      remove: name => classes.delete(name),
      contains: name => classes.has(name),
      toggle: (name, on) => (on ? classes.add(name) : classes.delete(name)),
    },
  };
}
const providers = element('firebaseui-auth-container');
const user = {
  email: scenario.email === undefined ? 'relay@privaterelay.appleid.com' : scenario.email,
  getIdToken: () => Promise.resolve('firebase-token'),
};
const reject = code => Promise.reject(Object.assign(new Error(code), { code }));

class Auth {
  signInWithPopup(provider) {
    out.popup = provider;
    return scenario.popupError ? reject(scenario.popupError) : Promise.resolve({ user });
  }
  getRedirectResult() {
    if (scenario.redirectError) return reject(scenario.redirectError);
    return Promise.resolve({ user: scenario.redirectUser ? user : null });
  }
  signInWithEmailAndPassword(email, password) {
    out.credentials = [email, password];
    return Promise.resolve({ user });
  }
}
const auth = Object.assign(() => new Auth(), { Auth, GoogleAuthProvider: { PROVIDER_ID: 'google.com' } });

class AuthUI {
  constructor(instance) { this.auth = instance; }
  isPendingRedirect() { return Boolean(scenario.pendingRedirect); }
  start(selector, config) {
    this.config = config;
    out.starts.push({ selector, signInOptions: config.signInOptions, signInSuccessUrl: config.signInSuccessUrl });
    providers.childElementCount = config.signInOptions.length;
    this.auth.getRedirectResult().then(
      result => result && result.user && this.finish(result),
      error => { out.unhandled = error.code || String(error); }
    );
    config.callbacks.uiShown();
  }
  finish(result) {
    this.config.callbacks.signInSuccessWithAuthResult(result);
    providers.childElementCount = 0;
  }
  click(provider) {
    return this.auth.signInWithPopup(provider).then(
      result => this.finish(result),
      error => { out.passedOn = error.code || String(error); }
    );
  }
}

let ui;
const windowListeners = {};
const context = {
  console,
  addEventListener: (type, fn) => { windowListeners[type] = fn; },
  navigator: { platform: scenario.platform || 'Win32' },
  document: { getElementById: element },
  FormData: class { constructor() { this.fields = []; } append(k, v) { this.fields.push([k, v]); } },
  fetch: (url, init) => {
    out.requests.push({ url, method: init.method, fields: init.body.fields });
    if (scenario.opaqueRedirect) {
      return Promise.resolve({ type: 'opaqueredirect', status: 0, ok: false });
    }
    const status = scenario.status || (scenario.refused ? 401 : 200);
    const ok = status >= 200 && status < 300;
    const body = ok
      ? { redirect_uri: 'https://chatgpt.com/connector_platform_oauth_redirect?code=omi_code_1&state=state-1' }
      : (scenario.refusedBody || { error_description: scenario.refused });
    return Promise.resolve({
      type: 'basic',
      status,
      ok,
      headers: { get: () => null },
      json: () => (scenario.notJson ? Promise.reject(new SyntaxError('not JSON')) : Promise.resolve(body)),
    });
  },
  location: { set href(value) { out.location = value; }, reload: () => { out.reloaded = true; } },
};
context.window = context;
context.firebase = { initializeApp() {}, auth };
context.firebaseui = { auth: { AuthUI: class extends AuthUI { constructor(a) { super(a); ui = this; } } } };
createContext(context);

(async () => {
  const settle = () => new Promise(resolve => setImmediate(resolve));
  const inline = html.split('<script>')[1].split('</script>')[0];
  runInContext(inline, context);
  await settle();
  if (scenario.click) await ui.click(scenario.click);
  await settle();
  if (scenario.allowAccess) {
    const onClick = element('connect-button').listeners.click;
    if (onClick) onClick();
  }
  if (scenario.restored) windowListeners.pageshow?.({ persisted: true });
  await settle();
  out.message = element('error-message').classList.contains('is-visible') ? element('error-text').textContent : null;
  out.buttons = providers.style.display === 'none' ? 0 : providers.childElementCount;
  out.consentHidden = Boolean(element('consent-retry').hidden);
  out.signedInLabel = element('signed-in-label').textContent;
  console.log(JSON.stringify(out));
})();
"""


def _run_page(**scenario) -> dict:
    html = TEMPLATES.get_template("mcp_oauth_authorize.html").render(
        client_name="ChatGPT",
        permissions=["Read your Omi memories"],
        oauth_params={
            "response_type": "code",
            "client_id": "omi-chatgpt-prod",
            "redirect_uri": "https://chatgpt.com/connector_platform_oauth_redirect",
            "resource": "https://api.omi.me/v1/mcp/sse",
            "scope": "memories.read",
            "state": "state-1",
            "code_challenge": "a" * 43,
            "code_challenge_method": "S256",
        },
        firebase_config={
            "apiKey": "test-api-key",
            "authDomain": "based-hardware.firebaseapp.com",
            "projectId": "based-hardware",
        },
    )
    result = subprocess.run(
        ["node", "-e", HARNESS],
        input=json.dumps({"html": html, "scenario": scenario}),
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    return json.loads(result.stdout)


def test_apple_private_relay_sign_in_and_consent_completes():
    page = _run_page(click="apple.com", allowAccess=True)

    assert page["message"] is None
    assert page["reloaded"] is False
    assert page["signedInLabel"] == "Signed in as relay@privaterelay.appleid.com"
    assert page["location"] == "https://chatgpt.com/connector_platform_oauth_redirect?code=omi_code_1&state=state-1"
    assert page["starts"][0]["signInSuccessUrl"] is None


def test_redirect_return_without_user_explains_failure_instead_of_looping():
    page = _run_page(pendingRedirect=True)

    assert page["reloaded"] is False
    assert page["message"] == (
        "Sign-in was not finished. Allow pop-ups for this page and try again, or open it in another browser."
    )
    assert page["buttons"] == 2
    assert _run_page()["message"] is None


def test_failed_redirect_explains_provider_mismatch():
    page = _run_page(pendingRedirect=True, redirectError="auth/account-exists-with-different-credential")

    assert page["reloaded"] is False
    assert page["message"] == "This email already signs in to Omi another way. Use the way you signed in before."
    assert page["unhandled"] is None


@pytest.mark.parametrize("provider", ["google.com", "apple.com"])
def test_blocked_popup_still_reaches_redirect_fallback(provider):
    page = _run_page(click=provider, popupError="auth/popup-blocked")

    assert page["passedOn"] == "auth/popup-blocked"
    assert page["message"] is None


@pytest.mark.parametrize(
    ("code", "message"),
    [
        ("auth/popup-closed-by-user", "Sign-in was not finished. Choose Google or Apple to try again."),
        (
            "auth/account-exists-with-different-credential",
            "This email already signs in to Omi another way. Use the way you signed in before.",
        ),
        (
            "auth/web-storage-unsupported",
            "Google and Apple sign-in do not work in this browser. Open this page in another browser.",
        ),
    ],
)
def test_popup_failure_shows_message_and_keeps_buttons(code, message):
    page = _run_page(click="apple.com", popupError=code)

    assert page["message"] == message
    assert page["buttons"] == 2
    assert page["passedOn"] == "auth/popup-closed-by-user"


def test_opaque_redirect_on_consent_shows_error_instead_of_reloading():
    page = _run_page(click="apple.com", allowAccess=True, opaqueRedirect=True)

    assert page["reloaded"] is False
    assert page["message"] == "Authorization was interrupted before it could finish. Please try again."
    assert page["consentHidden"] is False


@pytest.mark.parametrize(
    ("status", "refused_body", "not_json", "expected_message"),
    [
        (401, {"error_description": "Invalid Omi sign-in token"}, False, "Invalid Omi sign-in token"),
        (
            403,
            {"detail": {"code": "account_deletion_in_progress", "retryable": False}},
            False,
            "We could not complete authorization. Please try again.",
        ),
        (502, {}, True, "We could not complete authorization. Please try again."),
    ],
)
def test_refused_or_malformed_consent_response_surfaces_clean_error(status, refused_body, not_json, expected_message):
    page = _run_page(
        click="apple.com",
        allowAccess=True,
        status=status,
        refusedBody=refused_body,
        notJson=not_json,
    )

    assert page["reloaded"] is False
    assert page["location"] is None
    assert page["message"] == expected_message
    if status in (401, 403):
        assert page["buttons"] == 2
        assert page["consentHidden"] is True


def test_bfcache_restore_reloads_stale_page():
    assert _run_page(restored=True)["reloaded"] is True
