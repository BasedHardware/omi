"""SCA-6392: the Pusher development lane stamps its source and proves it on the digest.

The fat Pusher image config carries no source label before this guard, so a
production admission that only had the digest could not bind it to a commit.
These tests pin the build-time stamp, the registry readback that gates the
receipt, and the missing/mismatched-label refusals.
"""

from pathlib import Path

import pytest

from scripts import verify_pusher_image_revision_label as guard

REPO = Path(__file__).resolve().parents[3]
WORKFLOW = REPO / '.github/workflows/gcp_backend_pusher_auto_deploy.yml'
MANUAL = REPO / '.github/workflows/gcp_backend_pusher.yml'
SHA = 'b07ef11b9ba921cceabb75855c1afe0c7c947ffc'
OTHER_SHA = '9ec43c5c2d1a1a1b3d0f8f7e6d5c4b3a2918f7e6'
DIGEST = 'sha256:' + '1' * 64
REPOSITORY = 'gcr.io/based-hardware-dev/pusher'
REFERENCE = f'{REPOSITORY}@{DIGEST}'


def inspector(config):
    seen = []

    def inspect(ref):
        seen.append(ref)
        return config

    inspect.seen = seen
    return inspect


def labelled(revision=SHA):
    return {'Labels': {guard.REVISION_LABEL: revision}, 'Env': ['PATH=/opt/venv/bin']}


def test_admits_the_pushed_digest_labelled_with_the_checked_out_source():
    inspect = inspector(labelled())
    assert guard.verify(REPOSITORY, DIGEST, SHA, inspect=inspect) == REFERENCE
    # The read must address the immutable digest, never a mutable tag.
    assert inspect.seen == [REFERENCE]


def test_refuses_an_image_without_any_labels():
    with pytest.raises(guard.RevisionLabelError, match='carries no org.opencontainers.image.revision'):
        guard.verify(REPOSITORY, DIGEST, SHA, inspect=inspector({}))


def test_refuses_null_labels():
    with pytest.raises(guard.RevisionLabelError, match='carries no org.opencontainers.image.revision'):
        guard.verify(REPOSITORY, DIGEST, SHA, inspect=inspector({'Labels': None}))


def test_refuses_labels_that_omit_the_revision():
    config = {'Labels': {'org.opencontainers.image.title': 'pusher'}}
    with pytest.raises(guard.RevisionLabelError, match='carries no org.opencontainers.image.revision'):
        guard.verify(REPOSITORY, DIGEST, SHA, inspect=inspector(config))


def test_refuses_an_empty_revision_label():
    with pytest.raises(guard.RevisionLabelError, match='carries no org.opencontainers.image.revision'):
        guard.verify(REPOSITORY, DIGEST, SHA, inspect=inspector(labelled('')))


def test_refuses_a_different_source_sha():
    with pytest.raises(guard.RevisionLabelError, match=f'not the checked-out source {SHA}'):
        guard.verify(REPOSITORY, DIGEST, SHA, inspect=inspector(labelled(OTHER_SHA)))


def test_refuses_a_truncated_sha_label():
    with pytest.raises(guard.RevisionLabelError, match='not the checked-out source'):
        guard.verify(REPOSITORY, DIGEST, SHA, inspect=inspector(labelled(SHA[:7])))


def test_refuses_a_mutable_tag_instead_of_a_digest():
    with pytest.raises(guard.RevisionLabelError, match='is not sha256:'):
        guard.verify(REPOSITORY, SHA[:7], SHA, inspect=inspector(labelled()))


def test_refuses_a_short_expected_sha():
    with pytest.raises(guard.RevisionLabelError, match='full 40-character checked-out commit SHA'):
        guard.verify(REPOSITORY, DIGEST, SHA[:7], inspect=inspector(labelled()))


def test_refuses_an_image_config_the_registry_cannot_render():
    with pytest.raises(guard.RevisionLabelError, match='has no image config to read'):
        guard.verify(REPOSITORY, DIGEST, SHA, inspect=inspector(None))


def test_cli_reports_a_missing_label_and_fails(monkeypatch, capsys):
    monkeypatch.setattr(guard, 'inspect_image_config', lambda ref: {})
    assert guard.main(['--repository', REPOSITORY, '--digest', DIGEST, '--expected-sha', SHA]) == 1
    assert 'carries no org.opencontainers.image.revision' in capsys.readouterr().err


def test_cli_admits_a_matching_label(monkeypatch, capsys):
    monkeypatch.setattr(guard, 'inspect_image_config', lambda ref: labelled())
    assert guard.main(['--repository', REPOSITORY, '--digest', DIGEST, '--expected-sha', SHA]) == 0
    assert f'{guard.REVISION_LABEL}={SHA}' in capsys.readouterr().out


def test_build_stamps_the_checked_out_source_at_build_time():
    text = WORKFLOW.read_text(encoding='utf-8')
    build = text.index('- name: Build and Push Docker image')
    push = text.index('docker push', build)
    assert '--label "org.opencontainers.image.revision=${GITHUB_SHA}"' in text[build:push]


def test_receipts_cannot_be_recorded_before_the_pushed_digest_is_verified():
    text = WORKFLOW.read_text(encoding='utf-8')
    build = text.index('- name: Build and Push Docker image')
    verify = text.index('verify_pusher_image_revision_label.py', build)
    record = text.index('pusher_release_receipt.py record-live')
    qualify = text.index('pusher_release_receipt.py record-qualification')
    assert build < verify < record < qualify
    step = text[text.rindex('- name:', build, verify) : record]
    assert '--digest "$PUSHER_IMAGE_DIGEST"' in step
    assert '--expected-sha "$GITHUB_SHA"' in step


def test_manual_development_lane_stamps_and_verifies_the_same_image():
    """The manual workflow also publishes the fat Pusher image for development.

    A source-identity invariant that holds on only one of the two publishing
    lanes is not an invariant: an operator dispatch would put an unlabelled
    digest behind the same receipt.
    """
    text = MANUAL.read_text(encoding='utf-8')
    build = text.index('docker build \\\n              --label "org.opencontainers.image.revision=${CHECKED_OUT_SHA}"')
    resolve = text.index('PUSHER_IMAGE_DIGEST="$(gcloud container images describe', build)
    verify = text.index('verify_pusher_image_revision_label.py', resolve)
    assert build < resolve < verify
    call = text[verify : verify + 300]
    assert '--digest "$PUSHER_IMAGE_DIGEST"' in call
    assert '--expected-sha "$CHECKED_OUT_SHA"' in call
