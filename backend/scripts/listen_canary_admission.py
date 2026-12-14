"""Read Release's run-bound decisions and publish immutable Actions artifacts."""

from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import tempfile
import time
from urllib.parse import quote
from urllib.request import Request, urlopen

DECISION_SECONDS = 600
POLL_SECONDS = 60


class AdmissionError(RuntimeError):
    pass


@dataclass(frozen=True)
class StageRequest:
    schema_version: int
    head_sha: str
    run_id: str
    attempt: str
    old_share: int
    new_share: int
    nonce: str
    deadline: int

    @property
    def transition(self):
        return f'{self.old_share}-{self.new_share}'


class Admission:
    def __init__(self, sha, run_id, attempt, bucket, consume):
        if not re.fullmatch(r'[a-f0-9]{40}', sha):
            raise AdmissionError('expected the pinned workflow SHA')
        if not all(re.fullmatch(r'[1-9][0-9]*', value) for value in (run_id, attempt)):
            raise AdmissionError('expected a workflow run and attempt')
        if not re.fullmatch(r'[a-z0-9][a-z0-9._-]+[a-z0-9]', bucket):
            raise AdmissionError('decision bucket is unavailable')
        self.binding = dict(schema_version=1, head_sha=sha, run_id=run_id, attempt=attempt)
        self.object_url = f'https://storage.googleapis.com/storage/v1/b/{bucket}/o/' + quote(
            f'listen-canary/admission/v1/{run_id}/{attempt}.json', safe=''
        )
        self.consume = consume
        self.approved = None

    def _snapshot(self):
        try:
            token = subprocess.check_output(['gcloud', 'auth', 'print-access-token'], text=True, timeout=20).strip()
            headers = {'Authorization': f'Bearer {token}'}
            with urlopen(Request(self.object_url, headers=headers), timeout=20) as response:
                generation = json.load(response)['generation']
            if not isinstance(generation, str) or not re.fullmatch(r'[1-9][0-9]*', generation):
                raise ValueError('invalid generation')
            url = f'{self.object_url}?alt=media&ifGenerationMatch={generation}'
            with urlopen(Request(url, headers=headers), timeout=20) as response:
                obj = json.loads(response.read(64 * 1024 + 1))
            if not isinstance(obj, dict) or any(obj.get(key) != value for key, value in self.binding.items()):
                raise ValueError('snapshot binding mismatch')
            if not isinstance(obj['decisions'], dict):
                raise ValueError('invalid decisions')
            return generation, obj['decisions']
        except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
            raise AdmissionError('Release admission snapshot unreadable') from error

    @staticmethod
    def _allowed(decisions, request, *, consuming=False):
        decision = decisions.get(request.transition)
        if not isinstance(decision, dict) or decision.get('request') != asdict(request):
            raise AdmissionError('Release admission binding mismatch or withdrawal')
        expires = decision.get('expires')
        lease_expires = decision.get('lease_expires')
        if (
            decision.get('state') != 'allow'
            or type(expires) is not int
            or expires > request.deadline
            or type(lease_expires) is not int
            or expires > lease_expires
            or lease_expires <= time.time()
            or (consuming and expires <= time.time())
        ):
            raise AdmissionError('Release admission denied, expired or withdrawn')
        return expires

    @staticmethod
    def _publish(name, document):
        try:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / 'request.json'
                path.write_text(json.dumps(document) + '\n')
                env = {
                    key: value
                    for key, value in os.environ.items()
                    if key.startswith(('ACTIONS_RUNTIME_', 'ACTIONS_RESULTS_', 'ACTIONS_CACHE_', 'GITHUB_'))
                    or key in ('PATH', 'HOME', 'RUNNER_TEMP', 'HTTPS_PROXY', 'NO_PROXY')
                }
                env.update(INPUT_NAME=name, INPUT_PATH=str(path))
                env.update(
                    {
                        'INPUT_RETENTION-DAYS': '3',
                        'INPUT_IF-NO-FILES-FOUND': 'error',
                        'INPUT_OVERWRITE': 'false',
                        'INPUT_INCLUDE-HIDDEN-FILES': 'false',
                        'INPUT_ARCHIVE': 'true',
                    }
                )
                subprocess.run(
                    [os.environ['LISTEN_ARTIFACT_NODE'], os.environ['LISTEN_ARTIFACT_UPLOADER']],
                    env=env,
                    check=True,
                    timeout=60,
                )
        except (KeyError, OSError, subprocess.SubprocessError) as error:
            raise AdmissionError('Listen admission artifact upload failed') from error

    def request(self, old_share, new_share, deadline):
        end = min(deadline, time.monotonic() + DECISION_SECONDS)
        request = StageRequest(
            **self.binding,
            old_share=old_share,
            new_share=new_share,
            nonce=secrets.token_hex(16),
            deadline=int(time.time() + max(0, end - time.monotonic())),
        )
        prefix = f"listen-canary-request-{request.run_id}-{request.attempt}"
        self._publish(f'{prefix}-{request.transition}', asdict(request))
        while time.monotonic() < end:
            generation, decisions = self._snapshot()
            if self.approved is not None:
                self._allowed(decisions, self.approved)
            if request.transition in decisions:
                expires = self._allowed(decisions, request, consuming=True)
                self.consume(request, generation)
                if time.monotonic() >= end or time.time() >= expires:
                    break
                self.approved = request
                return
            time.sleep(max(0, min(POLL_SECONDS, end - time.monotonic())))
        raise AdmissionError('Release admission deadline expired')

    def check_withdrawal(self):
        if self.approved is not None:
            _, decisions = self._snapshot()
            self._allowed(decisions, self.approved)

    def receipt(self, path, outcome, details):
        stage = asdict(self.approved) if self.approved is not None else None
        path.write_text(json.dumps(dict(self.binding, outcome=outcome, stage=stage, details=details)) + '\n')
