"""Behavior of the page where a person allows an app (templates/oauth_authenticate.html).

Loads the page through GET /v1/oauth/authorize, runs its own scripts in node against
stand-ins for the DOM, Firebase and FirebaseUI, and records what the page sends, where
it goes and what it shows.
"""

import json
import shutil
import subprocess
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from routers import oauth

pytestmark = pytest.mark.skipif(shutil.which('node') is None, reason='node is not installed')

APP = {
    'id': 'app-1',
    'name': 'Test App',
    'category': 'other',
    'author': 'Test Author',
    'description': 'An invented app',
    'image': '/invented.png',
    'private': False,
    'approved': True,
    'capabilities': ['external_integration'],
    'external_integration': {'app_home_url': 'https://app.example.test/home'},
}

HARNESS = """
const { createContext, runInContext } = require('node:vm');
const { html, scenario } = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
const out = { requests: [], location: null, reloaded: false, starts: [], prevented: false };

const elements = {};
function element(id) {
  const listeners = {}, classes = new Set();
  return elements[id] ??= {
    id, value: '', textContent: '', hidden: false, disabled: false, style: {}, childElementCount: 0, listeners,
    addEventListener(type, fn) { listeners[type] = fn; },
    classList: {
      add: name => classes.add(name), remove: name => classes.delete(name), contains: name => classes.has(name),
      toggle: (name, on) => (on ? classes.add(name) : classes.delete(name)),
    },
  };
}
const providers = element('firebaseui-auth-container');
const user = { getIdToken: () => Promise.resolve('firebase-token') };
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

// Follows FirebaseUI 6.0.1: a closed window is ignored, a finished sign-in removes the buttons.
class AuthUI {
  constructor(instance) { this.auth = instance; }
  isPendingRedirect() { return Boolean(scenario.pendingRedirect); }
  start(selector, config) {
    this.config = config;
    out.starts.push(config.signInOptions);
    providers.childElementCount = config.signInOptions.length;
    this.auth.getRedirectResult().then(result => result.user && this.finish(result), error => { out.unhandled = error.code; });
    config.callbacks.uiShown();
  }
  finish(result) {
    this.config.callbacks.signInSuccessWithAuthResult(result);
    providers.childElementCount = 0;
  }
  click(provider) {
    return this.auth.signInWithPopup(provider).then(result => this.finish(result), error => { out.passedOn = error.code; });
  }
}
let ui;
const windowListeners = {};
const context = {
  console, setTimeout: fn => { out.timer = fn; return 1; }, clearTimeout: () => { out.timer = null; },
  addEventListener: (type, fn) => { windowListeners[type] = fn; },
  navigator: { platform: scenario.platform || 'Win32', userAgent: scenario.userAgent || 'Desktop' },
  document: { getElementById: element },
  FormData: class { constructor() { this.fields = []; } append(key, value) { this.fields.push([key, value]); } },
  fetch: (url, init) => {
    out.requests.push({ url, method: init.method, fields: init.body.fields });
    const ok = !scenario.refused;
    const body = ok
      ? { uid: 'user 1', redirect_url: scenario.redirectUrl || 'https://app.example.test/home', state: 'state-1' }
      : { detail: scenario.refused };
    return Promise.resolve({ ok, json: () => (scenario.notJson ? Promise.reject(new SyntaxError('not JSON')) : Promise.resolve(body)) });
  },
  location: { set href(value) { out.location = value; }, reload: () => { out.reloaded = true; } },
};
context.window = context;
if (!scenario.noFirebase) context.firebase = { initializeApp() {}, auth };
if (!scenario.noFirebase && !scenario.noFirebaseUi) {
  context.firebaseui = { auth: { AuthUI: class extends AuthUI { constructor(a) { super(a); ui = this; } } } };
}
createContext(context);

(async () => {
  const settle = () => new Promise(resolve => setImmediate(resolve));
  const inline = [...html.matchAll(/<script>([\\s\\S]*?)<\\/script>/g)].map(match => match[1]);
  if (scenario.librariesHang) {
    runInContext(inline[0], context);
    out.timer();
  } else {
    for (const script of inline) {
      try { runInContext(script, context); } catch (error) { out.scriptError = String(error); }
    }
  }
  await settle();
  if (scenario.click) await ui.click(scenario.click);
  if (scenario.email) {
    element('email-input').value = 'pat@example.com';
    element('password-input').value = 'invented';
    const submit = element('email-sign-in-form').listeners.submit;
    if (submit) submit({ preventDefault() { out.prevented = true; } });
  }
  if (scenario.restored) windowListeners.pageshow?.({ persisted: true });
  await settle();
  out.message = element('error-message').classList.contains('is-visible') ? element('error-text').textContent : null;
  out.buttons = providers.style.display === 'none' ? 0 : providers.childElementCount;
  out.note = !element('in-app-browser-note').hidden;
  console.log(JSON.stringify(out));
})();
"""


def _open_page(**scenario) -> dict:
    app = FastAPI()
    app.include_router(oauth.router)
    with patch.object(oauth, 'get_available_app_by_id', return_value=APP):
        response = TestClient(app).get('/v1/oauth/authorize', params={'app_id': 'app-1', 'state': 'state-1'})
    assert response.status_code == 200
    result = subprocess.run(
        ['node', '-e', HARNESS],
        input=json.dumps({'html': response.text, 'scenario': scenario}),
        capture_output=True,
        text=True,
        timeout=20,
        check=True,
    )
    return {**json.loads(result.stdout), 'csrf_cookie': response.cookies[oauth.OAUTH_CSRF_COOKIE_NAME]}


PROVIDERS = ['google.com', 'apple.com']
SIGN_INS = [{'click': 'google.com'}, {'click': 'apple.com'}, {'email': True}]


@pytest.mark.parametrize('platform', ['Win32', 'Linux x86_64', 'Linux armv81', 'MacIntel', 'iPhone'])
def test_google_and_apple_are_offered_on_every_device(platform):
    assert _open_page(platform=platform)['starts'] == [PROVIDERS]


@pytest.mark.parametrize('sign_in', SIGN_INS)
@pytest.mark.parametrize(
    ('redirect_url', 'location'),
    [
        ('https://app.example.test/home', 'https://app.example.test/home?uid=user%201&state=state-1'),
        ('https://app.example.test/home?x=1', 'https://app.example.test/home?x=1&uid=user%201&state=state-1'),
    ],
)
def test_every_sign_in_sends_the_same_request_and_returns_to_the_app(sign_in, redirect_url, location):
    # Third-party apps depend on this exact exchange. It also passes on the page as it
    # was before Apple was offered everywhere.
    page = _open_page(platform='MacIntel', redirectUrl=redirect_url, **sign_in)

    assert page['requests'] == [
        {
            'url': '/v1/oauth/token',
            'method': 'POST',
            'fields': [
                ['firebase_id_token', 'firebase-token'],
                ['app_id', 'app-1'],
                ['csrf_token', page['csrf_cookie']],
                ['state', 'state-1'],
            ],
        }
    ]
    assert page['location'] == location


@pytest.mark.parametrize('provider', PROVIDERS)
@pytest.mark.parametrize(
    ('code', 'message'),
    [
        ('auth/popup-closed-by-user', 'Sign-in was not finished. Choose Google or Apple to try again.'),
        (
            'auth/account-exists-with-different-credential',
            'This email already signs in to Omi another way. Use the way you signed in before.',
        ),
        (
            'auth/web-storage-unsupported',
            'Google and Apple sign-in do not work in this browser. Open this page in another browser.',
        ),
        ('auth/internal-error', 'Sign-in failed. Please try again.'),
    ],
)
def test_an_unfinished_sign_in_window_leaves_a_message_and_the_buttons(provider, code, message):
    page = _open_page(platform='MacIntel', click=provider, popupError=code)

    assert page['message'] == message
    assert page['buttons'] == 2
    # FirebaseUI must not act on the original error: it has no working page for some of them.
    assert page['passedOn'] == 'auth/popup-closed-by-user'


def test_a_replaced_sign_in_window_is_not_reported():
    assert _open_page(click='apple.com', popupError='auth/cancelled-popup-request')['message'] is None


@pytest.mark.parametrize('provider', PROVIDERS)
def test_a_blocked_popup_still_reaches_the_redirect_fallback(provider):
    page = _open_page(click=provider, popupError='auth/popup-blocked')

    assert page['passedOn'] == 'auth/popup-blocked'
    assert page['message'] is None


def test_a_redirect_that_brings_no_account_back_is_explained():
    page = _open_page(pendingRedirect=True)

    assert page['message'].startswith('Sign-in was not finished. Allow pop-ups for this page')
    assert page['buttons'] == 2
    assert _open_page()['message'] is None


def test_a_failed_redirect_is_explained():
    page = _open_page(pendingRedirect=True, redirectError='auth/account-exists-with-different-credential')

    assert page['message'].startswith('This email already signs in to Omi another way.')
    assert 'unhandled' not in page


@pytest.mark.parametrize('sign_in', [{'click': 'google.com'}, {'click': 'apple.com'}])
def test_a_refused_account_can_be_changed(sign_in):
    page = _open_page(platform='MacIntel', refused='This app is private.', **sign_in)

    assert page['message'] == 'This app is private.'
    assert page['buttons'] == 2
    assert page['location'] is None
    # Google otherwise reuses the only signed-in account without asking.
    assert page['starts'][1:] == [
        [{'provider': 'google.com', 'customParameters': {'prompt': 'select_account'}}, 'apple.com']
    ]


@pytest.mark.parametrize(
    'answer',
    [{'refused': {'code': 'account_pending_deletion', 'retryable': False}}, {'refused': 'x', 'notJson': True}],
)
def test_an_answer_without_a_sentence_is_shown_as_one(answer):
    page = _open_page(platform='MacIntel', click='apple.com', **answer)

    assert page['message'] == 'We could not complete sign-in. Please try again.'
    assert page['buttons'] == 2


@pytest.mark.parametrize('scenario', [{'noFirebase': True}, {'librariesHang': True}])
def test_missing_sign_in_library_is_explained_and_the_form_stays_on_the_page(scenario):
    page = _open_page(email=True, **scenario)

    assert page['message'].startswith('Sign-in could not load.')
    assert page['prevented'] is True
    assert page['requests'] == []


def test_email_still_works_when_only_the_button_library_is_missing():
    assert _open_page(noFirebaseUi=True)['message'].startswith('Sign-in could not load.')
    assert _open_page(noFirebaseUi=True, email=True)['location'].startswith('https://app.example.test/home?uid=')


def test_page_restored_by_the_back_button_starts_again():
    assert _open_page(restored=True)['reloaded'] is True


def test_browser_inside_another_android_app_gets_a_way_out():
    web_view = 'Mozilla/5.0 (Linux; Android 14; Pixel 8 Build/AP1A; wv) AppleWebKit/537.36 Chrome/120.0 Mobile'

    assert _open_page(userAgent=web_view)['note'] is True
    assert _open_page(userAgent=web_view.replace('; wv', ''))['note'] is False
