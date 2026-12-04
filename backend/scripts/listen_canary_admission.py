"""Release admission on the pinned Listen workflow commit."""

from dataclasses import dataclass
import json
import re
import secrets
import subprocess
import time

REPOSITORY = 'BasedHardware/omi'
RELEASE_ACTOR = 'Git-on-my-level'
WORKFLOW_ACTOR = 'github-actions[bot]'
DECISION_SECONDS = 600
POLL_SECONDS = 60


class AdmissionError(RuntimeError):
    pass


@dataclass(frozen=True)
class Request:
    run_id: str
    attempt: str
    old_share: int
    new_share: int
    nonce: str

    @property
    def context(self) -> str:
        return f'listen-canary-admission/{self.run_id}/{self.old_share}-{self.new_share}'

    @property
    def description(self) -> str:
        return f'{self.run_id}/{self.attempt}/{self.old_share}/{self.new_share}/{self.nonce}'


class Admission:
    def __init__(self, sha: str, run_id: str, attempt: str):
        if not re.fullmatch(r'[a-f0-9]{40}', sha):
            raise AdmissionError('expected the pinned workflow SHA')
        if not all(re.fullmatch(r'[1-9][0-9]*', value) for value in (run_id, attempt)):
            raise AdmissionError('expected a workflow run and attempt')
        self.sha = sha
        self.run_id = run_id
        self.attempt = attempt
        self.approved: Request | None = None

    @staticmethod
    def _api(*args: str):
        try:
            return json.loads(subprocess.check_output(['gh', 'api', *args], timeout=30))
        except (OSError, ValueError, subprocess.SubprocessError) as error:
            raise AdmissionError('commit status unavailable') from error

    def _latest(self, request: Request):
        pages = self._api(f'repos/{REPOSITORY}/commits/{self.sha}/statuses?per_page=100', '--paginate', '--slurp')
        for page in pages:
            for status in page:
                if status.get('context') == request.context:
                    return status
        raise AdmissionError('admission status missing')

    def _decision(self, request: Request) -> str:
        status = self._latest(request)
        state = status.get('state')
        actor = (status.get('creator') or {}).get('login')
        if status.get('description') != request.description:
            raise AdmissionError('admission binding mismatch')
        if state == 'pending' and actor == WORKFLOW_ACTOR:
            return state
        if state == 'success' and actor == RELEASE_ACTOR:
            return state
        raise AdmissionError('release admission denied or untrusted')

    def request(self, old_share: int, new_share: int, deadline: float) -> None:
        request = Request(self.run_id, self.attempt, old_share, new_share, secrets.token_hex(16))
        end = min(deadline, time.monotonic() + DECISION_SECONDS)
        self._api(
            '-X',
            'POST',
            f'repos/{REPOSITORY}/statuses/{self.sha}',
            '-f',
            'state=pending',
            '-f',
            f'context={request.context}',
            '-f',
            f'description={request.description}',
        )
        while time.monotonic() < end:
            self.check_withdrawal()
            if self._decision(request) == 'success':
                if time.monotonic() >= end:
                    break
                self.approved = request
                return
            time.sleep(max(0, min(POLL_SECONDS, end - time.monotonic())))
        raise AdmissionError('release admission deadline expired')

    def check_withdrawal(self) -> None:
        if self.approved is not None and self._decision(self.approved) != 'success':
            raise AdmissionError('release admission withdrawn')
