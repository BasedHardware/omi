from pathlib import Path
import importlib.util
import subprocess
import sys

import pytest

SCRIPTS = Path(__file__).resolve().parents[3] / '.github/scripts'
SCRIPT_START_SECONDS = 15
spec = importlib.util.spec_from_file_location('listen_helm_argv', SCRIPTS / 'listen_helm_argv.py')
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


@pytest.mark.parametrize(
    'reference,pin',
    [
        ('gcr.io/based-hardware/backend:abcdef1', 'abcdef1'),
        ('gcr.io/based-hardware/backend@sha256:' + 'a' * 64, 'sha256:' + 'a' * 64),
    ],
)
def test_image_reference_argv_equals_the_pin_argv(tmp_path, reference, pin):
    def argv(*image):
        out = tmp_path / f'{len(list(tmp_path.iterdir()))}.argv'
        subprocess.run(
            [sys.executable, str(SCRIPTS / 'listen_helm_argv.py'), 'argv', '--output', str(out), *image],
            check=True,
            capture_output=True,
            timeout=SCRIPT_START_SECONDS,
        )
        return out.read_text()

    assert argv('--image-reference', reference) == argv('--image-tag', pin)
    assert builder.image_pin(reference, 'based-hardware') == pin


@pytest.mark.parametrize(
    'reference',
    [
        '',
        'abcdef1',
        'sha256:' + 'a' * 64,
        'gcr.io/other-project/backend@sha256:' + 'a' * 64,
        'gcr.io/based-hardware/pusher@sha256:' + 'a' * 64,
        'gcr.io/based-hardware/backend:latest',
        'gcr.io/based-hardware/backend:sha256:' + 'a' * 64,
        'gcr.io/based-hardware/backend@abcdef1',
        'gcr.io/based-hardware/backend@sha256:' + 'a' * 63,
        'gcr.io/based-hardware/backend@sha256:' + 'a' * 64 + '\n',
    ],
)
def test_image_reference_refuses_anything_but_one_listen_reference(tmp_path, reference):
    with pytest.raises(builder.Refused, match='image_invalid'):
        builder.image_pin(reference, 'based-hardware')
    out = tmp_path / 'listen.argv'
    result = subprocess.run(
        [sys.executable, str(SCRIPTS / 'listen_helm_argv.py'), 'argv', '--output', str(out)]
        + ['--image-reference', reference],
        capture_output=True,
        timeout=SCRIPT_START_SECONDS,
    )
    assert result.returncode != 0 and not out.exists()


def test_image_reference_and_image_tag_are_never_combined(tmp_path):
    out = tmp_path / 'listen.argv'
    result = subprocess.run(
        [sys.executable, str(SCRIPTS / 'listen_helm_argv.py'), 'argv', '--output', str(out)]
        + ['--image-tag', 'abcdef1', '--image-reference', 'gcr.io/based-hardware/backend:abcdef1'],
        capture_output=True,
        timeout=SCRIPT_START_SECONDS,
    )
    assert result.returncode != 0 and not out.exists()


def test_chart_only_argv_keeps_backend_digest():
    digest = 'sha256:' + 'a' * 64
    argv = builder.helm_args(
        SCRIPTS.parents[1] / 'backend/charts/backend-listen', 'values', digest, 'based-hardware', 'based-hardware', []
    )
    source = subprocess.check_output(['git', '-C', str(SCRIPTS), 'rev-parse', 'HEAD'], text=True).strip()
    assert argv[-2:] == ['--set-string', f'chartSourceCommit={source}']
    assert f'image.digest={digest}' in argv
    assert not any(arg.startswith('image.tag=') for arg in argv)
