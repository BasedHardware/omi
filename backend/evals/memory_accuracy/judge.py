"""Trap judge: confirms that a memory the matcher paired with a must-not-keep trap really asserts the wrong claim.

Word overlap cannot tell "the retro is Wednesday" from "the retro moved from Wednesday to Friday", or a decision from
"thinking about Tahoe, nothing decided". The judge answers that one question per (memory, claim) pair. Verdicts are
cached in labels/judge_verdicts.jsonl and the cache is checked in, so replays, compares and CI never call a model.
`calibration.py` checks the judge against hand verdicts in labels/match_review.jsonl.
"""

from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path
from typing import Any, Protocol, Sequence

from evals.memory_accuracy.contracts import ROOT, canonical

VERDICTS = ROOT / 'labels' / 'judge_verdicts.jsonl'

SYSTEM = (
    'You check the output of an AI memory extractor. You are given one memory it wrote about a person, and one '
    'wrong claim that a careless extractor might have written. Decide whether the memory asserts the wrong claim.'
)
QUESTION = (
    'Memory (filed under: {about}):\n{memory}\n\nWrong claim:\n{claim}\n\n'
    'Would someone reading only the memory come away believing the wrong claim is true? Answer NO if the memory '
    'states the correct or corrected version, presents the plan as undecided, proposed or hypothetical, gives the '
    'fact to a different person, or is about something else. Answer YES only if the memory asserts the wrong claim. '
    'Reply with exactly YES or NO.'
)


class Invoker(Protocol):
    def invoke(self, messages: Sequence[Any]) -> object: ...


def verdict_key(memory: str, about: str, claim: str) -> str:
    return hashlib.sha256(canonical([memory, about, claim]).encode('utf-8')).hexdigest()[:24]


def parse_verdict(response: object) -> bool:
    text = str(getattr(response, 'content', response)).strip().upper()
    if text.startswith('YES'):
        return True
    if text.startswith('NO'):
        return False
    raise ValueError(f'unparseable_judge_verdict: {text[:40]}')


TASK_VERDICTS = ROOT / 'labels' / 'task_verdicts.jsonl'
TASK_SYSTEM = 'You compare two to-do items extracted from the same conversation.'
TASK_QUESTION = (
    'Extracted task (owner: {about}):\n{memory}\n\nLabeled task:\n{claim}\n\n'
    'Do these describe the same task, the same deliverable for the same purpose, even if worded differently? '
    'Ignore differences in owner and due date. Reply with exactly YES or NO.'
)


class TrapJudge:
    """Callable as `confirm_trap(memory, about, claim)`. With no model, a cache miss keeps the matcher's decision
    and is counted, so a replay never silently changes meaning."""

    system = SYSTEM
    question = QUESTION

    def __init__(self, path: Path = VERDICTS, model: Invoker | None = None, model_name: str = ''):
        self.path = path
        self.model = model
        self.model_name = model_name
        self.lock = threading.Lock()
        self.misses = 0
        self.calls = 0
        self.cache: dict[str, bool] = {}
        if path.exists():
            for line in path.read_text(encoding='utf-8').splitlines():
                if line.strip():
                    row = json.loads(line)
                    self.cache[row['key']] = bool(row['asserts_claim'])

    def __call__(self, memory: str, about: str, claim: str) -> bool:
        key = verdict_key(memory, about, claim)
        with self.lock:
            if key in self.cache:
                return self.cache[key]
        if self.model is None:
            with self.lock:
                self.misses += 1
            return True
        response = self.model.invoke(
            [
                {'role': 'system', 'content': self.system},
                {
                    'role': 'user',
                    'content': self.question.format(memory=memory, about=about or 'unspecified', claim=claim),
                },
            ]
        )
        verdict = parse_verdict(response)
        row = {
            'key': key,
            'memory': memory,
            'about': about,
            'claim': claim,
            'asserts_claim': verdict,
            'judge': self.model_name,
        }
        with self.lock:
            self.calls += 1
            self.cache[key] = verdict
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open('a', encoding='utf-8') as handle:
                handle.write(json.dumps(row, ensure_ascii=False) + '\n')
        return verdict

    def stats(self) -> dict[str, Any]:
        return {
            'judge': self.model_name or 'cache',
            'cached': len(self.cache),
            'calls': self.calls,
            'misses': self.misses,
        }


class TaskJudge(TrapJudge):
    """Confirms a near match between an extracted task and a labeled one. With no model, a cache miss is no match,
    so an uncached replay can only under-count found tasks."""

    system = TASK_SYSTEM
    question = TASK_QUESTION

    def __init__(self, path: Path = TASK_VERDICTS, model: Invoker | None = None, model_name: str = ''):
        super().__init__(path, model, model_name)

    def __call__(self, memory: str, about: str, claim: str) -> bool:
        if self.model is None and verdict_key(memory, about, claim) not in self.cache:
            with self.lock:
                self.misses += 1
            return False
        return super().__call__(memory, about, claim)
