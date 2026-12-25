import importlib.util
import base64
import io
import json
import os
import re
import stat
import subprocess
import sys
import urllib.error
from pathlib import Path

import pytest


def _load_module():
    backend = Path(__file__).resolve().parents[2]
    script_path = backend / 'scripts' / 'firebase_release_probe_token.py'
    spec = importlib.util.spec_from_file_location('firebase_release_probe_token', script_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _id_token(*, aud='based-hardware', sub='omi-release-probe'):
    claims = {
        'aud': aud,
        'iss': f'https://securetoken.google.com/{aud}',
        'sub': sub,
    }
    encoded = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode().rstrip('=')
    return f'header.{encoded}.signature'


def test_mint_probe_token_uses_fixed_uid_short_lived_custom_claims_and_discards_refresh(monkeypatch):
    module = _load_module()
    commands = []
    requests = []

    def fake_run(args, *, stage):
        commands.append((args, stage))
        if stage == 'secret_access':
            return 'firebase-api-key-that-must-not-leak'
        if stage == 'service_account':
            return 'deployer@based-hardware.iam.gserviceaccount.com'
        return 'gcp-access-token-that-must-not-leak'

    def fake_request(url, *, body, access_token, stage):
        requests.append((url, body, access_token, stage))
        if stage == 'custom_token_signing':
            return {'signedJwt': 'custom-token-that-must-not-leak'}
        return {
            'idToken': _id_token(),
            'refreshToken': 'refresh-token-that-must-not-leak',
        }

    monkeypatch.setattr(module, '_run_gcloud', fake_run)
    monkeypatch.setattr(module, '_request_json', fake_request)
    monkeypatch.setattr(module.time, 'time', lambda: 1_700_000_000)

    assert module.mint_probe_token('based-hardware-dev', 'based-hardware') == _id_token()
    assert commands[0][0][0:5] == ['gcloud', 'secrets', 'versions', 'access', 'latest']
    signing_url, signing_body, signing_access_token, signing_stage = requests[0]
    claims = json.loads(signing_body['payload'])
    assert signing_url.endswith(':signJwt')
    assert signing_access_token == 'gcp-access-token-that-must-not-leak'
    assert signing_stage == 'custom_token_signing'
    assert claims['uid'] == module.PROBE_UID
    assert claims['claims'] == {'release_probe': True}
    assert 'release_probe' not in claims
    assert claims['exp'] - claims['iat'] == module.CUSTOM_TOKEN_TTL_SECONDS
    exchange_url, exchange_body, exchange_access_token, exchange_stage = requests[1]
    assert 'firebase-api-key-that-must-not-leak' in exchange_url
    assert exchange_body == {'token': 'custom-token-that-must-not-leak', 'returnSecureToken': True}
    assert exchange_access_token is None
    assert exchange_stage == 'firebase_token_exchange'


def test_token_acquisition_failure_is_redacted_and_does_not_create_output(monkeypatch, tmp_path, capsys):
    module = _load_module()
    output = tmp_path / 'probe-token'
    monkeypatch.setattr(
        module,
        'mint_probe_token',
        lambda _secret_project, _firebase_project, **_kwargs: (_ for _ in ()).throw(
            module.ProbeTokenError('secret_access')
        ),
    )

    exit_code = module.main(
        ['--secret-project', 'omi-prod', '--firebase-project', 'based-hardware', '--token-output', str(output)]
    )

    report = json.loads(capsys.readouterr().out)
    assert exit_code == 1
    assert report == {
        'suite': 'omi_firebase_release_probe_token',
        'stage': 'secret_access',
        'error_class': 'operation_failed',
        'status': 'FAIL',
    }
    assert not output.exists()


def test_firebase_auth_exchange_failure_is_redacted(monkeypatch):
    module = _load_module()
    monkeypatch.setattr(
        module,
        '_request_json',
        lambda *_args, **_kwargs: (_ for _ in ()).throw(module.ProbeTokenError('firebase_token_exchange')),
    )

    try:
        module._exchange_custom_token('custom-token-that-must-not-leak', 'api-key-that-must-not-leak')
    except module.ProbeTokenError as error:
        assert error.stage == 'firebase_token_exchange'
    else:
        raise AssertionError('expected a redacted Firebase exchange failure')


def test_write_token_fails_closed_when_owner_only_permissions_are_unavailable(monkeypatch, tmp_path, capsys):
    module = _load_module()
    output = tmp_path / 'probe-token'
    monkeypatch.setattr(
        module,
        'mint_probe_token',
        lambda _secret_project, _firebase_project, **_kwargs: 'firebase-id-token-that-must-not-leak',
    )
    monkeypatch.delattr(module.os, 'fchmod', raising=False)

    exit_code = module.main(
        [
            '--secret-project',
            'omi-deploy',
            '--firebase-project',
            'omi-prod',
            '--token-output',
            str(output),
        ]
    )

    report = json.loads(capsys.readouterr().out)
    assert exit_code == 1
    assert report == {
        'suite': 'omi_firebase_release_probe_token',
        'stage': 'token_output',
        'error_class': 'operation_failed',
        'status': 'FAIL',
    }
    assert not output.exists()


@pytest.mark.skipif(
    not callable(getattr(os, 'fchmod', None)), reason='owner-only descriptor modes require POSIX fchmod'
)
def test_write_token_uses_owner_only_permissions(tmp_path):
    module = _load_module()
    output = tmp_path / 'probe-token'

    module.write_token(output, 'firebase-id-token-that-must-not-leak')

    assert output.read_text(encoding='utf-8') == 'firebase-id-token-that-must-not-leak'
    assert stat.S_IMODE(output.stat().st_mode) == 0o600


def test_mint_probe_token_rejects_a_token_for_a_different_firebase_auth_project(monkeypatch):
    module = _load_module()
    monkeypatch.setattr(module, '_access_secret', lambda _project: 'api-key-that-must-not-leak')
    monkeypatch.setattr(module, '_active_service_account', lambda: 'deployer@based-hardware.iam.gserviceaccount.com')
    monkeypatch.setattr(module, '_access_token', lambda: 'access-token-that-must-not-leak')
    monkeypatch.setattr(module, '_signed_custom_token', lambda _account, _token: 'custom-token-that-must-not-leak')
    monkeypatch.setattr(module, '_exchange_custom_token', lambda _custom, _key: _id_token(aud='wrong-project'))

    try:
        module.mint_probe_token('based-hardware-dev', 'based-hardware')
    except module.ProbeTokenError as error:
        assert error.stage == 'firebase_token_claims'
    else:
        raise AssertionError('expected Firebase auth-project mismatch')


def test_remote_signer_rejects_a_cross_project_service_account_before_iam_signing(monkeypatch):
    module = _load_module()
    monkeypatch.setattr(module, '_access_secret', lambda _project: 'api-key-that-must-not-leak')
    monkeypatch.setattr(
        module,
        '_request_json',
        lambda *_args, **_kwargs: pytest.fail('cross-project signer must be rejected before IAM signing'),
    )

    with pytest.raises(module.ProbeTokenError) as caught:
        module.mint_probe_token(
            'based-hardware-dev',
            'based-hardware',
            signer_service_account='firebase-adminsdk@based-hardware-dev.iam.gserviceaccount.com',
        )

    assert caught.value.stage == 'signer_service_account'
    assert caught.value.error_class == 'project_mismatch'


@pytest.mark.skipif(
    not callable(getattr(os, 'fchmod', None)), reason='owner-only descriptor modes require POSIX fchmod'
)
def test_local_signer_uses_matching_service_account_without_remote_iam(monkeypatch, tmp_path):
    module = _load_module()
    credentials = tmp_path / 'firebase-signer.json'
    credentials.write_text(
        json.dumps(
            {
                'type': 'service_account',
                'project_id': 'based-hardware',
                'private_key_id': 'fixed-key-id',
                'private_key': '-----BEGIN PRIVATE KEY-----\nnot-a-real-key\n-----END PRIVATE KEY-----\n',
                'client_email': 'firebase-probe@based-hardware.iam.gserviceaccount.com',
            }
        ),
        encoding='utf-8',
    )
    credentials.chmod(0o600)
    monkeypatch.setattr(
        module.subprocess,
        'run',
        lambda *args, **kwargs: subprocess.CompletedProcess(args=args, returncode=0, stdout=b'signature', stderr=b''),
    )
    monkeypatch.setattr(module.time, 'time', lambda: 1_700_000_000)

    token = module._signed_custom_token_locally(credentials, 'based-hardware')
    header_part, claims_part, signature_part = token.split('.')
    header = json.loads(base64.urlsafe_b64decode(header_part + '=' * (-len(header_part) % 4)))
    claims = json.loads(base64.urlsafe_b64decode(claims_part + '=' * (-len(claims_part) % 4)))

    assert header == {'alg': 'RS256', 'kid': 'fixed-key-id', 'typ': 'JWT'}
    assert claims['iss'] == 'firebase-probe@based-hardware.iam.gserviceaccount.com'
    assert claims['sub'] == claims['iss']
    assert claims['uid'] == module.PROBE_UID
    assert claims['claims'] == {'release_probe': True}
    assert claims['exp'] - claims['iat'] == module.CUSTOM_TOKEN_TTL_SECONDS
    assert base64.urlsafe_b64decode(signature_part + '=' * (-len(signature_part) % 4)) == b'signature'


def test_local_signer_fails_before_creating_a_key_file_when_private_modes_are_unavailable(monkeypatch, tmp_path):
    module = _load_module()
    monkeypatch.setattr(
        module,
        '_read_signer_credentials',
        lambda _path, _project: (
            'firebase-probe@based-hardware.iam.gserviceaccount.com',
            'fixed-key-id',
            '-----BEGIN PRIVATE KEY-----\nnot-a-real-key\n-----END PRIVATE KEY-----\n',
        ),
    )
    monkeypatch.delattr(module.os, 'fchmod', raising=False)
    monkeypatch.setattr(
        module.tempfile,
        'mkstemp',
        lambda **_kwargs: (_ for _ in ()).throw(AssertionError('temporary key file must not be created')),
    )

    with pytest.raises(module.ProbeTokenError) as error:
        module._signed_custom_token_locally(tmp_path / 'firebase-signer.json', 'based-hardware')

    assert error.value.stage == 'custom_token_signing'
    assert error.value.error_class == 'credential_unavailable'


@pytest.mark.skipif(
    not callable(getattr(os, 'fchmod', None)), reason='owner-only descriptor modes require POSIX fchmod'
)
def test_local_signer_rejects_cross_project_credentials_before_signing(monkeypatch, tmp_path):
    module = _load_module()
    credentials = tmp_path / 'firebase-signer.json'
    credentials.write_text(
        json.dumps(
            {
                'type': 'service_account',
                'project_id': 'based-hardware-dev',
                'private_key_id': 'fixed-key-id',
                'private_key': '-----BEGIN PRIVATE KEY-----\nnot-a-real-key\n-----END PRIVATE KEY-----\n',
                'client_email': 'firebase-probe@based-hardware-dev.iam.gserviceaccount.com',
            }
        ),
        encoding='utf-8',
    )
    credentials.chmod(0o600)
    monkeypatch.setattr(
        module.subprocess,
        'run',
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError('openssl must not run')),
    )

    try:
        module._signed_custom_token_locally(credentials, 'based-hardware')
    except module.ProbeTokenError as error:
        assert error.stage == 'signer_credentials'
        assert error.error_class == 'project_mismatch'
    else:
        raise AssertionError('expected signer project mismatch')


def test_remote_signing_permission_denial_has_bounded_classification(monkeypatch):
    module = _load_module()
    upstream_body = io.BytesIO(b'credential and request details that must not be read or printed')
    monkeypatch.setattr(
        module.urllib.request,
        'urlopen',
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            urllib.error.HTTPError('https://iamcredentials.googleapis.com', 403, 'forbidden', {}, upstream_body)
        ),
    )

    try:
        module._request_json(
            'https://iamcredentials.googleapis.com',
            body={'payload': 'must-not-leak'},
            access_token='must-not-leak',
            stage='custom_token_signing',
        )
    except module.ProbeTokenError as error:
        assert error.stage == 'custom_token_signing'
        assert error.error_class == 'permission_denied'
        assert upstream_body.tell() == 0
    else:
        raise AssertionError('expected permission denial')


def test_remote_signing_permission_denial_names_the_exact_iam_grant_on_stderr(monkeypatch, tmp_path, capsys):
    """Every development Pusher run from the named-signer cutover (2026-09-13)
    to the secret re-rotation (2026-09-20) failed at
    custom_token_signing/permission_denied -- the TokenCreator grant existed
    all along, but the GCP_CREDENTIALS key had been rotated to another service
    account. The remediation goes to stderr so the stdout JSON report stays
    machine-parsable; it must name the resolved caller identity, present a
    rotated credential as a cause equal to a missing grant, and never echo the
    upstream body or the access token."""
    module = _load_module()
    upstream_body = io.BytesIO(b'credential and request details that must not be read or printed')
    monkeypatch.setattr(
        module.urllib.request,
        'urlopen',
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            urllib.error.HTTPError('https://iamcredentials.googleapis.com', 403, 'forbidden', {}, upstream_body)
        ),
    )
    monkeypatch.setattr(module, '_access_secret', lambda _project: 'firebase-api-key')
    monkeypatch.setattr(module, '_access_token', lambda: 'deploy-identity-access-token')
    monkeypatch.setattr(
        module,
        '_active_service_account',
        lambda: 'deploy-identity@based-hardware-dev.iam.gserviceaccount.com',
    )
    output = tmp_path / 'probe-token'
    signer = 'firebase-adminsdk-4z2mm@based-hardware.iam.gserviceaccount.com'

    exit_code = module.main(
        [
            '--secret-project',
            'based-hardware-dev',
            '--firebase-project',
            'based-hardware',
            '--signer-service-account',
            signer,
            '--token-output',
            str(output),
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 1
    assert json.loads(captured.out) == {
        'suite': 'omi_firebase_release_probe_token',
        'stage': 'custom_token_signing',
        'error_class': 'permission_denied',
        'status': 'FAIL',
    }
    assert not output.exists()
    assert '(active identity: deploy-identity@based-hardware-dev.iam.gserviceaccount.com)' in captured.err
    assert 'rotated' in captured.err
    assert 'roles/iam.serviceAccountTokenCreator' in captured.err
    assert (
        "gcloud iam service-accounts add-iam-policy-binding "
        f"{signer} --member='serviceAccount:deploy-identity@based-hardware-dev.iam.gserviceaccount.com' "
        "--role='roles/iam.serviceAccountTokenCreator' --project=based-hardware"
    ) in captured.err
    assert 'must not be read' not in captured.err


def test_mint_probe_token_prefers_explicit_local_signer(monkeypatch, tmp_path):
    module = _load_module()
    signer = tmp_path / 'signer.json'
    signer.write_text('{}', encoding='utf-8')
    calls = []
    monkeypatch.setattr(module, '_access_secret', lambda project: calls.append(('secret', project)) or 'api-key')
    monkeypatch.setattr(
        module,
        '_signed_custom_token_locally',
        lambda path, project: calls.append(('local_signer', path, project)) or 'custom-token',
    )
    monkeypatch.setattr(
        module,
        '_active_service_account',
        lambda: (_ for _ in ()).throw(AssertionError('active deploy identity must not be selected')),
    )
    monkeypatch.setattr(
        module, '_exchange_custom_token', lambda token, key: calls.append(('exchange', token, key)) or _id_token()
    )

    assert (
        module.mint_probe_token('based-hardware-dev', 'based-hardware', signer_credentials_file=signer) == _id_token()
    )
    assert calls == [
        ('secret', 'based-hardware-dev'),
        ('local_signer', signer, 'based-hardware'),
        ('exchange', 'custom-token', 'api-key'),
    ]


def test_explicit_signer_service_account_signs_as_the_firebase_projects_account(monkeypatch):
    """The development lane authenticates against production Firebase.

    Identity Toolkit only accepts a custom token whose signer is authorized for
    that Firebase project, so a development deploy identity signing as itself
    fails at custom_token_signing. Naming the Firebase project's own signer
    makes IAM signJwt target that account instead.
    """
    module = _load_module()
    requests = []

    def fake_run(args, *, stage):
        if stage == 'secret_access':
            return 'firebase-api-key-that-must-not-leak'
        if stage == 'service_account':
            pytest.fail('an explicit signer must not fall back to the active identity')
        return 'gcp-access-token-that-must-not-leak'

    def fake_request(url, *, body, access_token, stage):
        requests.append((url, body, stage))
        if stage == 'custom_token_signing':
            return {'signedJwt': 'custom-token-that-must-not-leak'}
        return {'idToken': _id_token(), 'refreshToken': 'refresh-token-that-must-not-leak'}

    monkeypatch.setattr(module, '_run_gcloud', fake_run)
    monkeypatch.setattr(module, '_request_json', fake_request)
    monkeypatch.setattr(module.time, 'time', lambda: 1_700_000_000)

    signer = 'firebase-adminsdk-4z2mm@based-hardware.iam.gserviceaccount.com'
    assert module.mint_probe_token('based-hardware-dev', 'based-hardware', signer_service_account=signer) == _id_token()
    signing_url, signing_body, signing_stage = requests[0]
    assert signing_stage == 'custom_token_signing'
    assert 'firebase-adminsdk-4z2mm%40based-hardware.iam.gserviceaccount.com' in signing_url
    claims = json.loads(signing_body['payload'])
    assert claims['iss'] == signer
    assert claims['sub'] == signer
    assert claims['aud'] == module.CUSTOM_TOKEN_AUDIENCE
    assert claims['uid'] == module.PROBE_UID


def test_signer_service_account_must_look_like_a_service_account(monkeypatch):
    module = _load_module()

    monkeypatch.setattr(module, '_run_gcloud', lambda args, *, stage: 'firebase-api-key')
    monkeypatch.setattr(module, '_request_json', lambda *a, **k: pytest.fail('must reject before signing'))

    for bad in ('not-an-email', 'someone@example.com', 'a@b.gserviceaccount.com\nx'):
        with pytest.raises(module.ProbeTokenError) as caught:
            module.mint_probe_token('based-hardware-dev', 'based-hardware', signer_service_account=bad)
        assert caught.value.stage == 'signer_service_account'


def test_explicit_signer_from_a_foreign_project_fails_closed_before_signing(monkeypatch):
    """The named-signer path must keep the credentials-file path's fail-closed
    pairing: a signer from a project other than --firebase-project can never
    mint a token Identity Toolkit accepts, so reject before any IAM call."""
    module = _load_module()

    monkeypatch.setattr(module, '_run_gcloud', lambda args, *, stage: 'firebase-api-key')
    monkeypatch.setattr(module, '_request_json', lambda *a, **k: pytest.fail('must reject before any signing call'))

    with pytest.raises(module.ProbeTokenError) as caught:
        module.mint_probe_token(
            'based-hardware-dev',
            'based-hardware',
            signer_service_account='firebase-adminsdk@based-hardware-dev.iam.gserviceaccount.com',
        )

    assert caught.value.stage == 'signer_service_account'
    assert caught.value.error_class == 'project_mismatch'


REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
PROBE_ACTION = REPOSITORY_ROOT / '.github/actions/transcription-release-candidate-probe/action.yml'
DEPLOY_BACKEND_STACK_ACTION = REPOSITORY_ROOT / '.github/actions/deploy-backend-stack/action.yml'
GCP_BACKEND_WORKFLOW = REPOSITORY_ROOT / '.github/workflows/gcp_backend.yml'
SYNC_LEDGER_WORKFLOW = REPOSITORY_ROOT / '.github/workflows/sync_ledger_fence_cutover.yml'


def test_password_mode_signs_in_fixed_synthetic_probe_user_without_iam_signing(monkeypatch):
    module = _load_module()
    commands = []
    requests = []

    def fake_run(args, *, stage):
        commands.append((args, stage))
        if stage == 'secret_access':
            return 'firebase-api-key-that-must-not-leak'
        if stage == 'probe_credentials':
            return json.dumps(
                {
                    'email': 'omi-release-probe@internal.basedhardware.invalid',
                    'password': 'probe-password-that-must-not-leak',
                }
            )
        pytest.fail(f'password mode must not call IAM/gcloud stage {stage}')

    def fake_request(url, *, body, access_token, stage):
        requests.append((url, body, access_token, stage))
        return {
            'idToken': _id_token(aud='based-hardware', sub=module.PROBE_UID),
            'refreshToken': 'refresh-token-that-must-not-leak',
        }

    monkeypatch.setattr(module, '_run_gcloud', fake_run)
    monkeypatch.setattr(module, '_request_json', fake_request)

    token = module.mint_probe_token(
        'based-hardware-dev',
        'based-hardware',
        probe_password_secret='FIREBASE_RELEASE_PROBE_PASSWORD_CREDENTIALS',
    )
    assert token == _id_token(aud='based-hardware', sub=module.PROBE_UID)
    assert len(commands) == 2
    assert '--secret=FIREBASE_API_KEY' in commands[0][0]
    assert '--secret=FIREBASE_RELEASE_PROBE_PASSWORD_CREDENTIALS' in commands[1][0]
    assert len(requests) == 1
    url, body, access_token, stage = requests[0]
    assert url.startswith(f'{module.PASSWORD_SIGN_IN_URL}?key=')
    assert 'firebase-api-key-that-must-not-leak' in url
    assert body == {
        'email': 'omi-release-probe@internal.basedhardware.invalid',
        'password': 'probe-password-that-must-not-leak',
        'returnSecureToken': True,
    }
    assert access_token is None
    assert stage == 'firebase_password_sign_in'


def test_password_mode_fails_closed_when_signed_in_uid_is_not_the_probe_user(monkeypatch):
    module = _load_module()
    monkeypatch.setattr(module, '_access_secret', lambda _project: 'api-key')
    monkeypatch.setattr(
        module,
        '_access_named_secret',
        lambda _project, _name, *, stage: json.dumps({'email': 'real-user@example.com', 'password': 'pw'}),
    )
    monkeypatch.setattr(
        module,
        '_sign_in_with_password',
        lambda _email, _pw, _key: _id_token(aud='based-hardware', sub='some-real-customer-uid'),
    )

    with pytest.raises(module.ProbeTokenError) as caught:
        module.mint_probe_token(
            'based-hardware-dev',
            'based-hardware',
            probe_password_secret='FIREBASE_RELEASE_PROBE_PASSWORD_CREDENTIALS',
        )
    assert caught.value.stage == 'firebase_token_claims'


def test_password_mode_rejects_malformed_secret_invalid_name_and_conflicting_modes(monkeypatch, tmp_path):
    module = _load_module()
    monkeypatch.setattr(module, '_access_secret', lambda _project: 'api-key')
    monkeypatch.setattr(module, '_request_json', lambda *a, **k: pytest.fail('must fail before network call'))

    with pytest.raises(module.ProbeTokenError) as bad_name:
        module.mint_probe_token('based-hardware-dev', 'based-hardware', probe_password_secret='../bad name')
    assert bad_name.value.stage == 'probe_credentials'
    assert bad_name.value.error_class == 'invalid_secret_name'

    for bad_payload in (
        '',
        'not-json',
        '{}',
        json.dumps({'email': 'no-at-sign', 'password': 'pw'}),
        json.dumps({'email': 'probe@example.invalid', 'password': ''}),
        json.dumps({'email': 'probe@example.invalid', 'password': 'pw', 'extra': 'field'}),
        json.dumps({'email': 'probe@example.invalid', 'password': 'line1\nline2'}),
    ):
        monkeypatch.setattr(module, '_access_named_secret', lambda _p, _n, *, stage, v=bad_payload: v)
        with pytest.raises(module.ProbeTokenError) as caught:
            module.mint_probe_token(
                'based-hardware-dev',
                'based-hardware',
                probe_password_secret='FIREBASE_RELEASE_PROBE_PASSWORD_CREDENTIALS',
            )
        assert caught.value.stage == 'probe_credentials'
        assert caught.value.error_class == 'invalid_credentials'

    with pytest.raises(module.ProbeTokenError) as conflict1:
        module.mint_probe_token(
            'based-hardware-dev',
            'based-hardware',
            signer_service_account='signer@based-hardware.iam.gserviceaccount.com',
            probe_password_secret='FIREBASE_RELEASE_PROBE_PASSWORD_CREDENTIALS',
        )
    assert conflict1.value.stage == 'auth_mode'
    assert conflict1.value.error_class == 'conflicting_arguments'

    with pytest.raises(module.ProbeTokenError) as conflict2:
        module.mint_probe_token(
            'based-hardware-dev',
            'based-hardware',
            signer_credentials_file=tmp_path / 'key.json',
            probe_password_secret='FIREBASE_RELEASE_PROBE_PASSWORD_CREDENTIALS',
        )
    assert conflict2.value.stage == 'auth_mode'
    assert conflict2.value.error_class == 'conflicting_arguments'


def test_password_mode_failure_is_redacted_and_names_active_identity_on_stderr(monkeypatch, tmp_path, capsys):
    module = _load_module()
    monkeypatch.setattr(module, '_access_secret', lambda _project: 'firebase-api-key-secret')
    monkeypatch.setattr(
        module,
        '_access_named_secret',
        lambda _p, _n, *, stage: (_ for _ in ()).throw(module.ProbeTokenError('probe_credentials', 'command_failed')),
    )
    monkeypatch.setattr(
        module,
        '_active_service_account',
        lambda: 'omi-ci-deployer-dev@based-hardware-dev.iam.gserviceaccount.com',
    )
    output = tmp_path / 'probe-token'

    exit_code = module.main(
        [
            '--secret-project',
            'based-hardware-dev',
            '--firebase-project',
            'based-hardware',
            '--probe-password-secret',
            'FIREBASE_RELEASE_PROBE_PASSWORD_CREDENTIALS',
            '--token-output',
            str(output),
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 1
    assert json.loads(captured.out) == {
        'suite': 'omi_firebase_release_probe_token',
        'stage': 'probe_credentials',
        'error_class': 'command_failed',
        'status': 'FAIL',
    }
    assert not output.exists()
    assert 'omi-ci-deployer-dev@based-hardware-dev.iam.gserviceaccount.com' in captured.err
    assert 'firebase-api-key-secret' not in captured.err
    assert 'firebase-api-key-secret' not in captured.out


def test_development_backend_deploy_uses_fixed_synthetic_probe_password_secret():
    """Development deploy probes sign in directly as the one fixed synthetic
    omi-release-probe user via dev Secret Manager password credentials, so the
    dev deploy identity needs no IAM signJwt right on production Firebase and
    production deploys do not depend on the password secret."""
    workflow = GCP_BACKEND_WORKFLOW.read_text(encoding='utf-8')
    assert (
        "firebase_probe_password_secret: ${{ github.event.inputs.environment != 'prod' "
        "&& 'FIREBASE_RELEASE_PROBE_PASSWORD_CREDENTIALS' || '' }}"
    ) in workflow
    assert 'firebase_probe_signer_service_account:' not in workflow
    assert 'firebase_probe_signer_credentials:' not in workflow
    assert 'secrets.GCP_SERVICE_ACCOUNT' not in workflow

    stack = DEPLOY_BACKEND_STACK_ACTION.read_text(encoding='utf-8')
    assert 'firebase_probe_password_secret: ${{ inputs.firebase_probe_password_secret }}' in stack
    prod_smoke = stack[stack.index('Smoke promoted production serving API') :]
    assert '--probe-password-secret' not in prod_smoke
    assert 'FIREBASE_RELEASE_PROBE_PASSWORD_CREDENTIALS' not in prod_smoke


def test_sync_ledger_cutover_uses_fixed_synthetic_probe_password_for_dev_only():
    workflow = SYNC_LEDGER_WORKFLOW.read_text(encoding='utf-8')
    assert (
        "firebase_probe_password_secret: ${{ github.event.inputs.environment != 'prod' "
        "&& 'FIREBASE_RELEASE_PROBE_PASSWORD_CREDENTIALS' || '' }}"
    ) in workflow
    assert 'firebase_signer_service_account:' not in workflow
    assert 'firebase_signer_credentials:' not in workflow
    assert 'secrets.GCP_SERVICE_ACCOUNT' not in workflow


def test_workflows_never_use_falsy_empty_string_in_ternary_expressions():
    """In GitHub Actions expressions '' is falsy, so `cond && '' || 'X'` always evaluates to 'X'."""
    bad_ternary = re.compile(r"\$\{\{[^}]*&&\s*''\s*\|\|")
    offenders: list[str] = []
    for path in sorted((REPOSITORY_ROOT / '.github').rglob('*.yml')):
        text = path.read_text(encoding='utf-8')
        for lineno, line in enumerate(text.splitlines(), start=1):
            if bad_ternary.search(line):
                offenders.append(f'{path.relative_to(REPOSITORY_ROOT)}:{lineno}: {line.strip()}')
    assert offenders == [], 'Broken GitHub Actions ternary (empty string is falsy after &&): ' + '; '.join(offenders)


def test_empty_probe_password_secret_flag_fails_closed_without_fallback(monkeypatch, tmp_path, capsys):
    module = _load_module()
    monkeypatch.setattr(module, '_access_secret', lambda project: 'firebase-api-key-secret')
    monkeypatch.setattr(
        module,
        '_active_service_account',
        lambda: (_ for _ in ()).throw(AssertionError('must not fall back to active identity signing')),
    )
    output = tmp_path / 'probe-token'

    exit_code = module.main(
        [
            '--secret-project',
            'based-hardware-dev',
            '--firebase-project',
            'based-hardware',
            '--probe-password-secret',
            '',
            '--token-output',
            str(output),
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 1
    assert json.loads(captured.out) == {
        'suite': 'omi_firebase_release_probe_token',
        'stage': 'probe_credentials',
        'error_class': 'invalid_secret_name',
        'status': 'FAIL',
    }
    assert not output.exists()
    assert 'Unable to read probe credentials secret' not in captured.err


def test_duplicate_json_keys_in_probe_password_secret_fail_closed(monkeypatch, tmp_path, capsys):
    module = _load_module()
    monkeypatch.setattr(module, '_access_secret', lambda project: 'firebase-api-key-secret')
    monkeypatch.setattr(
        module,
        '_access_named_secret',
        lambda project, name, *, stage: '{"email":"a@b.test","password":"p1","password":"p2"}',
    )
    output = tmp_path / 'probe-token'

    exit_code = module.main(
        [
            '--secret-project',
            'based-hardware-dev',
            '--firebase-project',
            'based-hardware',
            '--probe-password-secret',
            'FIREBASE_RELEASE_PROBE_PASSWORD_CREDENTIALS',
            '--token-output',
            str(output),
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 1
    assert json.loads(captured.out) == {
        'suite': 'omi_firebase_release_probe_token',
        'stage': 'probe_credentials',
        'error_class': 'invalid_credentials',
        'status': 'FAIL',
    }
    assert not output.exists()
    assert 'Unable to read probe credentials secret' not in captured.err
    assert 'p1' not in captured.out and 'p1' not in captured.err
    assert 'p2' not in captured.out and 'p2' not in captured.err


def test_password_sign_in_rejection_and_http_exception_redact_secrets(monkeypatch, tmp_path, capsys):
    import http.client
    import io

    module = _load_module()
    sentinel_email = 'sentinel-probe-email@example.invalid'
    sentinel_password = 'sentinel-probe-password-98765'
    sentinel_key = 'sentinel-firebase-api-key-12345'
    monkeypatch.setattr(module, '_access_secret', lambda project: sentinel_key)
    monkeypatch.setattr(
        module,
        '_access_named_secret',
        lambda project, name, *, stage: json.dumps({'email': sentinel_email, 'password': sentinel_password}),
    )

    def raise_http_400(request, timeout=30):
        raise urllib.error.HTTPError(
            request.full_url,
            400,
            'Bad Request',
            hdrs=None,
            fp=io.BytesIO(f'INVALID_LOGIN_CREDENTIALS {sentinel_email} {sentinel_password} {sentinel_key}'.encode()),
        )

    monkeypatch.setattr(module.urllib.request, 'urlopen', raise_http_400)
    output = tmp_path / 'probe-token'
    exit_code = module.main(
        [
            '--secret-project',
            'based-hardware-dev',
            '--firebase-project',
            'based-hardware',
            '--probe-password-secret',
            'FIREBASE_RELEASE_PROBE_PASSWORD_CREDENTIALS',
            '--token-output',
            str(output),
        ]
    )
    captured = capsys.readouterr()
    assert exit_code == 1
    assert json.loads(captured.out) == {
        'suite': 'omi_firebase_release_probe_token',
        'stage': 'firebase_password_sign_in',
        'error_class': 'upstream_rejected',
        'status': 'FAIL',
    }
    assert not output.exists()
    for secret in (sentinel_email, sentinel_password, sentinel_key):
        assert secret not in captured.out
        assert secret not in captured.err

    def raise_incomplete_read(request, timeout=30):
        raise http.client.IncompleteRead(b'partial')

    monkeypatch.setattr(module.urllib.request, 'urlopen', raise_incomplete_read)
    exit_code2 = module.main(
        [
            '--secret-project',
            'based-hardware-dev',
            '--firebase-project',
            'based-hardware',
            '--probe-password-secret',
            'FIREBASE_RELEASE_PROBE_PASSWORD_CREDENTIALS',
            '--token-output',
            str(output),
        ]
    )
    captured2 = capsys.readouterr()
    assert exit_code2 == 1
    assert json.loads(captured2.out) == {
        'suite': 'omi_firebase_release_probe_token',
        'stage': 'firebase_password_sign_in',
        'error_class': 'transport_error',
        'status': 'FAIL',
    }
    assert not output.exists()
    for secret in (sentinel_email, sentinel_password, sentinel_key):
        assert secret not in captured2.out
        assert secret not in captured2.err


def test_production_deploy_workflows_do_not_depend_on_probe_password_secret():
    for rel in (
        '.github/workflows/desktop_backend_prod.yml',
        '.github/workflows/gcp_backend_pusher.yml',
    ):
        text = (REPOSITORY_ROOT / rel).read_text(encoding='utf-8')
        assert '--probe-password-secret' not in text, rel
        assert 'FIREBASE_RELEASE_PROBE_PASSWORD_CREDENTIALS' not in text, rel


def test_probe_action_supports_password_secret_and_keeps_transient_signer_cleanup():
    action = PROBE_ACTION.read_text(encoding='utf-8')
    assert '--probe-password-secret "$FIREBASE_PROBE_PASSWORD_SECRET"' in action
    assert '--signer-credentials-file' in action
    assert 'chmod 600 "$signer_file"' in action
    # The key must not outlive the probe.
    assert 'rm -f "$token_file" ${signer_file:+"$signer_file"}' in action
    assert 'rm -f "$signer_file"' in action


WORKFLOWS_DIR = REPOSITORY_ROOT / '.github' / 'workflows'
SIGNER_ARGUMENT_PATTERN = re.compile(r'--signer-service-account[ =]"\$([A-Za-z_][A-Za-z0-9_]*)"')
STEP_BOUNDARY = re.compile(r'(?m)^(?=\s*- name: )')


def _signer_argument_violations(text: str, source: str) -> list[str]:
    """A named probe signer must be the documented variable's value if ever used."""
    violations: list[str] = []
    for step in STEP_BOUNDARY.split(text):
        for match in SIGNER_ARGUMENT_PATTERN.finditer(step):
            env_name = match.group(1)
            mapping = f'{env_name}: ${{{{ vars.FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT }}}}'
            if mapping not in step:
                violations.append(
                    f'{source}: --signer-service-account "${env_name}" must be fed from '
                    'vars.FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT in the same step; a signer '
                    'named from any other source is not tied to the --firebase-project it '
                    'must sign for.'
                )
    return violations


def test_every_workflow_probe_signer_argument_is_the_documented_variable() -> None:
    violations: list[str] = []
    for pattern in ('*.yml', '*.yaml'):
        for workflow in sorted(WORKFLOWS_DIR.glob(pattern)):
            violations.extend(_signer_argument_violations(workflow.read_text(encoding='utf-8'), workflow.name))
    assert violations == []


def test_no_workflow_uses_cross_project_signjwt_for_release_probes() -> None:
    """No workflow may pass --signer-service-account to firebase_release_probe_token.py:
    dev lanes authenticate as the single synthetic omi-release-probe user via
    --probe-password-secret, and prod lanes sign with their own prod identity."""
    for pattern in ('*.yml', '*.yaml'):
        for workflow in sorted(WORKFLOWS_DIR.glob(pattern)):
            text = workflow.read_text(encoding='utf-8')
            assert '--signer-service-account' not in text, workflow.name
            assert 'FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT' not in text, workflow.name


def test_signer_guard_rejects_the_deploy_identity_and_coincidental_secret_names() -> None:
    def synthetic_probe_step(source: str) -> str:
        return f'''  deploy:
    steps:
      - name: Probe
        env:
          FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT: ${{{{ {source} }}}}
        run: |
          python3 backend/scripts/firebase_release_probe_token.py \\
            --firebase-project based-hardware \\
            --signer-service-account "$FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT"
'''

    for source in (
        'secrets.GCP_CREDENTIALS',
        'secrets.GCP_SERVICE_ACCOUNT',
        'vars.SOME_OTHER_SIGNER',
    ):
        violations = _signer_argument_violations(synthetic_probe_step(source), 'probe.yml')
        assert violations, source

    assert (
        _signer_argument_violations(synthetic_probe_step('vars.FIREBASE_PROBE_SIGNER_SERVICE_ACCOUNT'), 'probe.yml')
        == []
    )
