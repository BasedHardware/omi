"""One invented person's recordings, sent through production's own steps in a random order while things break.

A seed fixes everything the bench decides: who records what and how, the order of the steps, and every fault. The
real code picks its own ids and timestamps, so a seed repeats the plan, not every byte.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass, field, replace
import random
import time

from testing.lifecycle_sim import outcomes, recordings
from testing.lifecycle_sim.recordings import Recording
from testing.lifecycle_sim.world import StepFailed, World

SCHEDULED = ('/v1/conversations-v3/sweep', '/v2/enrichment/sweep', '/v2/cap-hold-recovery/sweep')
PIECE = 30  # seconds of audio the pusher stores at once
GO_PASSES = ('publish', 'summary', 'session_audio', 'promote', 'compute_expiry', 'reopen_hidden')
WAITS = (61, 61, 130, 310, 310, 610, 1300, 1900, 3700, 3700, 7300)  # what the calm after the faults is made of
MOST_TURNS = 600  # then the faults end, whatever a device still has to do
GO_TROUBLE = ('before', 'after', 'error', 'lost')
PYTHON_TROUBLE = ('kill_before', 'kill_after', 'refused', 'lost', 'audio_down')


@dataclass
class Plan:
    """What a scenario fixes in advance. A None is drawn from the seed."""

    seed: int
    name: str = ''
    engine: str | None = None  # 'go' or 'python'
    kinds: tuple[str, ...] | None = None  # 'live', 'batch' or 'upload', one per recording
    trouble: float | None = None  # how often a step is broken
    # 'delete', 'storage_off', 'garbage', 'bad', 'big', 'late', 'copy', 'switch', 'named', 'offline', and never drawn: 'misheard', 'unnamed', 'overlap'
    extras: tuple[str, ...] | None = None
    known: bool | None = None  # whether Go Batch already serves this person
    late_piece: int | None = None  # which half minute the phone brings late: 0 is the first
    quiet_last: bool = False  # let every other recording finish before the late words arrive
    only: tuple[str, ...] = ()  # break only these steps
    open: str = ''  # a bug nobody has fixed yet: how the one problem this journey must show begins


@dataclass
class Part:
    """One recording and what its device still has to do with it, in order."""

    said: Recording
    kind: str
    ahead: list = field(default_factory=list)
    conversation: str = ''
    tokens: list[str] = field(default_factory=list)  # pusher sessions that are still alive
    jobs: list[str] = field(default_factory=list)
    answers: list = field(default_factory=list)
    started: bool = False
    captioned: int = 0  # seconds whose live words were stored
    refused: set[int] = field(default_factory=set)  # seconds the server would not take, so the phone keeps them


class Journey:
    def __init__(self, world: World, plan: Plan, note=lambda *_: None):
        self.w, self.plan, self.note = world, plan, note
        self.rng = rng = random.Random(plan.seed)
        self.uid = f'person{plan.seed}'
        self.engine = plan.engine or rng.choice(('go', 'go', 'go', 'python'))
        self.trouble = rng.choice((0.0, 0.1, 0.25)) if plan.trouble is None else plan.trouble
        extras = plan.extras
        if extras is None:
            extras = tuple(
                name
                for name, odds in {
                    'delete': 0.25,
                    'storage_off': 0.12,
                    'garbage': 0.15,
                    'bad': 0.15,
                    'big': 0.05,
                    'late': 0.35,
                    'copy': 0.25,
                    'switch': 0.15,
                    'named': 0.2,
                    'offline': 0.1,
                }.items()
                if rng.random() < odds
            )
        self.extras = extras
        self.known = rng.random() < 0.7 if plan.known is None else plan.known
        self.writes: Counter = Counter()  # how many writes each step usually makes, to aim faults
        self.surprises: list[str] = []
        self.deleted: set[tuple[int, int]] = set()
        self.unsure: set[tuple[int, int]] = set()
        self.named: set[tuple[int, int]] = set()
        self.storage_off = False
        self.parts = self._people(plan.kinds or tuple(rng.choices(('live', 'batch', 'upload'), k=rng.randint(1, 3))))
        self.once: list = []
        if 'delete' in extras:
            self.once.append(self.delete_one)
        if 'storage_off' in extras:
            self.once.append(self.turn_storage_off)
        if 'garbage' in extras:
            self.once.append(self.send_garbage)
        if 'switch' in extras:
            self.once.append(self.switch_engine)
        if 'named' in extras:
            self.once.append(self.name_speaker)

    def may_meet_an_open_bug(self) -> bool:
        """Its phone brings audio beside a recording's own, or the person deletes or closes one recording among others.
        That is where every bug marked `open` in cases.py, and every one described with them, was found."""
        beside = {'late', 'copy', 'overlap'} & set(self.extras) and any(part.kind != 'upload' for part in self.parts)
        return bool(beside or {'delete', 'storage_off'} & set(self.extras) and len(self.parts) > 1)

    def describe(self) -> str:
        parts = ' '.join(f'{part.kind}:{len(part.said.voices)}s' for part in self.parts)
        return f"{self.engine} trouble={self.trouble} {parts} {','.join(self.extras)}"

    def _voices(self) -> tuple[int, ...]:
        rng, voices = self.rng, []
        while len(voices) < 40:
            voices += [rng.choice((1, 1, 2, 3))] * rng.randint(8, 25) + [0] * rng.choice((0, 0, 3, 12))
        return tuple(voices[: rng.choice((40, 55, 70))])

    def _people(self, kinds) -> list[Part]:
        rng, parts = self.rng, []
        at = 0
        base = self.plan.seed % 200 * 10
        for index, kind in enumerate(kinds):
            voices = self._voices()
            if index == 0 and 'bad' in self.extras and len(kinds) > 1:
                voices = tuple(recordings.POISON if voice else 0 for voice in voices)
            if index == 0 and 'big' in self.extras:
                voices = tuple(recordings.WORDY if voice else 0 for voice in voices * 3)
            said = Recording(base + index, at, voices)
            at += len(voices)
            parts.append(said)
            at += rng.choice((2, 20, 200, 400))
        # Waiting moves what is stored, never when it was said, so the last word is already old enough to close a card.
        first = int(time.time()) - at - rng.choice((700, 2400, 5000))
        saids = [replace(said, start=first + said.start) for said in parts]
        return [self._device(said, kind, index) for index, (said, kind) in enumerate(zip(saids, kinds))]

    def _device(self, said: Recording, kind: str, index: int) -> Part:
        part = Part(said, kind, conversation=f'c{self.plan.seed}x{index}')
        length = len(said.voices)
        if kind == 'upload':
            part.ahead = [(self.upload, 0, length)]
            return part
        part.ahead = [(self.start,)]
        pieces = [(at, min(at + PIECE, length)) for at in range(0, length, PIECE)]
        missing = None
        if 'offline' in self.extras:  # the socket delivers nothing, and the phone brings the whole recording
            pieces, missing = [], (0, length)
        elif 'late' in self.extras and len(pieces) > 1:
            index = self.rng.randrange(len(pieces)) if self.plan.late_piece is None else self.plan.late_piece
            missing = pieces.pop(index)
        for start, end in pieces:
            part.ahead += [(self.save, start, end)] + ([(self.caption, end, missing)] if kind == 'live' else [])
        part.ahead += [(self.end,), (self.close,)]
        if missing:
            if 'overlap' in self.extras:  # the phone's file also holds seconds the socket delivered
                missing = max(0, missing[0] - 5), min(length, missing[1] + 5)
            part.ahead += [(self.quiet,)] * self.plan.quiet_last + [(self.upload, *missing)]
        elif 'copy' in self.extras:
            part.ahead.append((self.upload, 0, length))
        return part

    # --- running a step, perhaps breaking it

    def step(self, role: str, name: str, *args, calm=False):
        """``(True, answer)``, or ``(False, None)`` when the step died or raised."""
        fault, blameless = None, not self.w.go_faults.path.exists()
        if not calm and (not self.plan.only or name in self.plan.only) and self.rng.random() < self.trouble:
            fault = {'at': self.rng.randint(1, max(3, self.writes[name] + 1)), 'mode': self.rng.choice(PYTHON_TROUBLE)}
        try:
            answer = self.w.step(role, name, *args, fault=fault)
        except StepFailed as failure:
            if fault is None and blameless and self.w.go.poll() is None:
                self.surprises.append(str(failure))
            self._after(name, fault, False, None)
            return False, None
        entry = self.w.log[-1]
        self.writes[name] = max(self.writes[name], entry.get('effects') or 0)
        self._after(name, fault, not entry.get('killed'), answer)
        return not entry.get('killed'), answer

    def _after(self, name, fault, ok, answer) -> None:
        for line in self.w.go_faults.fired():
            self.note('  workerd broke:', line)
        if self.w.go.poll() is not None:
            self.w.kill_go()
            self.w.start_go()
        if name == 'look' and answer:
            answer = {'cards': [outcomes.brief(card) for card in answer['cards']], 'hidden': len(answer['hidden'])}
        self.note(name, fault or '', ok, answer)

    def go(self, name: str, calm=False) -> None:
        trouble, blameless = None, not self.w.go_faults.path.exists()
        if not calm and (not self.plan.only or name in self.plan.only) and self.rng.random() < self.trouble:
            trouble = self.rng.choice(GO_TROUBLE)
            commit = self.rng.random() < 0.5
            self.w.go_faults.arm(self.rng.randint(1, 3 if commit else 4), trouble, self.w.go.pid, commit)
        ok = True
        try:
            self.w.go_pass(name)
        except (StepFailed, OSError) as failure:
            ok = False
            if trouble is None and blameless:
                self.surprises.append(str(failure))
        if trouble == 'error':  # the others wait for the next write, whoever asks for it, even in the calm
            self.w.go_faults.disarm()
        self._after('go ' + name, trouble, ok, None)

    # --- the devices

    def start(self, part: Part) -> bool:
        ok, _ = self.step('listen', 'start_live', self.uid, part.conversation, part.said.start, part.kind == 'batch')
        part.started = part.started or ok
        return ok

    def save(self, part: Part, start: int, end: int) -> bool:
        if not part.tokens:
            part.tokens.append(f'pusher{self.rng.getrandbits(40):x}')
        ok, _ = self.step(
            'pusher', 'save_live_audio', self.uid, part.conversation, asdict(part.said), start, end, part.tokens[-1],
            part.kind == 'batch',
        )  # fmt: skip
        if not ok:
            part.tokens.clear()  # that pusher is gone; the socket replays the same audio to a new one
        return ok

    def caption(self, part: Part, end: int, missing=None) -> bool:
        misheard = 'misheard' in self.extras
        ok, _ = self.step(
            'listen', 'caption_live', self.uid, part.conversation, asdict(part.said), end, misheard, missing
        )
        part.captioned = end if ok else part.captioned
        return ok

    def end(self, part: Part) -> bool:
        ok, answer = self.step('home', 'end_live', self.uid, part.conversation)
        return ok and answer[0] < 500 and answer[0] != 429

    def close(self, part: Part) -> bool:
        return self.step('pusher', 'close_live', self.uid, part.conversation, part.tokens)[0]

    def quiet(self, _part: Part) -> bool:
        self.settle(4)
        return True

    def upload(self, part: Part, start: int, end: int) -> bool:
        ok, answer = self.step('intake', 'upload', self.uid, asdict(part.said), start, end, self._name(part))
        if not ok:
            return False
        status, body = answer
        part.answers.append((status, body.get('code') or body.get('status') if isinstance(body, dict) else body))
        if status in (200, 202) and body.get('job_id'):
            part.jobs.append(body['job_id'])
        if status < 300:
            part.refused -= set(range(start, end))
            part.ahead.append((self.poll, start, end))
            return True
        if status == 409:
            part.refused |= set(range(start, end))
        return status < 500 and status != 429

    def _name(self, part: Part) -> str:
        """The phone stamps a live recording's files with its conversation, which is how the server knows them after a
        deletion. A name also needs the phone's capture manifest while the recording exists (see phone_upload_stack),
        so until then the bench sends the file without one, as a phone killed before the stamp does."""
        gone = part.kind != 'upload' and any(recording == part.said.number for recording, _ in self.deleted)
        return part.conversation if gone and 'unnamed' not in self.extras else ''

    def poll(self, part: Part, start: int, end: int) -> bool:
        """The phone forgets its file only when the job says the words are kept."""
        if not part.jobs:
            return True
        ok, answer = self.step('intake', 'upload_status', self.uid, part.jobs[-1])
        if not ok:
            return False
        status, body = answer
        state = body.get('status') if isinstance(body, dict) else None
        part.answers.append((status, state))
        if status == 404 or state in ('failed', 'partial_failure', 'expired'):
            if len(part.jobs) < 4:
                part.ahead.append((self.upload, start, end))
            return True
        return state in ('completed', 'kept_on_device')

    # --- once in a journey

    def delete_one(self) -> bool:
        ok, seen = self.step('home', 'look', self.uid, calm=True)
        cards = [card['card'] for card in seen['cards'] if card['status'] == 200] if ok else []
        started = {part.conversation: part for part in self.parts if part.started}
        ids = [card['id'] for card in cards] or list(started)
        if not ids:
            return False
        target = self.rng.choice(ids)
        said = {second for card in cards if card['id'] == target for second in outcomes.said_on(card)}
        if target in started:
            said |= {(started[target].said.number, second) for second in started[target].said.spoken}
        ok, answer = self.step('home', 'delete', self.uid, target)
        if ok and answer[0] < 300:
            self.deleted |= said
            self.note('deleted', target, len(said), answer)
            return True
        self.unsure |= said  # it broke halfway: the person sees an error, and the words may be gone or not
        return ok and answer[0] < 500

    def name_speaker(self) -> bool:
        """The person says who spoke one line of a card."""
        ok, seen = self.step('home', 'look', self.uid, calm=True)
        lines = [
            (card['card']['id'], line)
            for card in (seen['cards'] if ok else [])
            if card['status'] == 200
            for line in card['card']['transcript_segments']
        ]
        if not lines:
            return False
        card, line = self.rng.choice(lines)
        ok, answer = self.step('home', 'name_speaker', self.uid, card, line['id'])
        if ok and answer[0] == 200:
            self.named = set(outcomes.said_on({'transcript_segments': [line]}))
        return ok and answer[0] < 500

    def turn_storage_off(self) -> bool:
        ok, answer = self.step('home', 'set_storage', self.uid, False)
        self.storage_off = True
        return ok and answer[0] < 300

    def send_garbage(self) -> bool:
        return self.step('intake', 'upload_garbage', self.uid, int(time.time()) - 6000)[0]

    def switch_engine(self) -> bool:
        self.engine = 'python' if self.engine == 'go' else 'go'
        return self.step('serving', 'open_go_intake', self.engine == 'go', calm=True)[0]

    # --- production's own turns

    def _due(self, everything=False) -> list[dict]:
        now = time.time()
        return [
            row for row in self.w.tasks.rows() if not row['done'] and (everything or (row['schedule_at'] or 0) <= now)
        ]

    def deliver(self, task: dict, calm=False) -> None:
        role = 'intake' if task['path'].startswith('/v2/') or 'finalization' in task['path'] else 'serving'
        ok, answer = self.step(role, 'deliver', task, calm=calm)
        status = answer[0] if ok else None
        self.note('  delivered', task['path'], status, str(answer)[:120])
        done = ok and 200 <= status < 300
        task.update(deliveries=task['deliveries'] + 1, done=task['done'] or done)
        if not done and not task['done']:
            task['schedule_at'] = time.time() + min(300, 10 * 2 ** min(task['deliveries'], 5))
        self.w.tasks.update(task)

    def production(self) -> None:
        """One random turn of one production process."""
        turn = self.rng.choices(
            ('tasks', 'again', 'gpu', 'drain', 'serve', 'go', 'wait', 'sweep', 'kill go'),
            (30, 5, 20, 12, 6, 25, 10, 3, 3),
        )[0]
        if turn == 'tasks':
            if due := self._due():
                self.deliver(self.rng.choice(due))
        elif turn == 'again':  # Cloud Tasks may deliver a finished task once more
            if rows := [row for row in self.w.tasks.rows() if row['done']]:
                self.deliver(self.rng.choice(rows))
        elif turn == 'gpu':
            self.step('gpu', 'gpu', 1)
        elif turn == 'drain':
            self.step('serving', 'drain_records')
        elif turn == 'serve':
            self.step('serving', 'serve')
        elif turn == 'sweep':
            self.sweep()
        elif turn == 'go':
            self.go(self.rng.choice([name for name in GO_PASSES if name in self.plan.only] or GO_PASSES))
        elif turn == 'wait':
            self.w.wait(self.rng.choice((15, 61, 61, 400)))
        elif self.trouble:
            self.w.kill_go()
            self.w.start_go()

    def sweep(self, calm=False) -> None:
        """What a clock starts: every server's own loops, Cloud Scheduler's calls and the hourly sealing job."""
        self.step('home', 'housekeeping', calm=calm)
        for path in SCHEDULED:
            ok, answer = self.step('intake', 'scheduled', path, calm=calm)
            if ok and calm and answer[0] >= 300:
                self.surprises.append(f'{path}: {answer}')
        self.step('serving', 'seal_dead_recordings', [name for part in self.parts for name in part.tokens], calm=calm)

    def settle(self, rounds: int, check=None) -> list[str]:
        """Nothing breaks any more: every process takes its turns and the waits grow, until the person has it all."""
        problems = ['never checked']
        for turn, seconds in enumerate(WAITS[:rounds]):
            self.w.wait(seconds)
            self.step('serving', 'drain_records', calm=True)
            self.step('serving', 'serve', calm=True)
            self.sweep(calm=True)
            for _ in range(2):
                while (self.step('gpu', 'gpu', 1, calm=True)[1] or 0) > 0:
                    pass
                self.w.wait(11)
                for name in GO_PASSES:
                    self.go(name, calm=True)
                for task in self._due():
                    self.deliver(task, calm=True)
            if check and turn >= (4 if self.deleted else 1):  # what comes back after a deletion may take a while
                problems = check()
                if not problems:
                    break
        return problems

    # --- the whole of it

    def run(self) -> list[str]:
        self.step('serving', 'open_go_intake', self.engine == 'go', calm=True)
        self.step('home', 'seed_user', self.uid, calm=True)
        if self.engine == 'go' and self.known:
            # Go Batch takes a live recording only from a person it already serves.
            first = Recording(self.parts[0].said.number + 9, self.parts[0].said.start - 1200, (1,) * 12)
            part = Part(first, 'upload')
            self.parts.append(part)
            trouble, self.trouble = self.trouble, 0
            self.upload(part, 0, 12)
            self.trouble = trouble
        started_with = self.engine
        storm = self.rng.randint(5, 20) if self.trouble else 0  # what still breaks once the devices are done
        for _ in range(MOST_TURNS):
            if not self.once and not any(act[0] != self.poll for part in self.parts for act in part.ahead):
                if not storm:
                    break
                storm -= 1
                self.production()
                continue
            waiting = [part for part in self.parts if part.ahead]
            choice = self.rng.random()
            if self.once and (choice < 0.08 or not waiting):
                action = self.rng.choice(self.once)
                if action() or self.rng.random() < 0.2:
                    self.once.remove(action)
            elif waiting and choice < 0.5:
                part = self.rng.choice(waiting)
                action, *args = part.ahead[0]
                if action != self.poll and action(part, *args):
                    part.ahead.pop(0)
            else:
                self.production()
            self.trouble *= 0.995  # an endless storm would only test patience
        if started_with == 'go' and self.engine != 'go':
            # A person Go serves waits while its intake is paused, so the pause has to end.
            self.switch_engine()
        problems = self.settle(len(WAITS), self.check)
        if not problems:
            problems = self.afterwards()
        return problems

    def check(self) -> list[str]:
        for part in self.parts:
            while part.ahead:
                action, *args = part.ahead[0]
                if not action(part, *args):
                    break
                part.ahead.pop(0)
        ok, seen = self.step('home', 'look', self.uid, calm=True)
        for task in self._due(everything=True):  # a person who presses play waits for the merge
            if 'audio-merge' in task['path']:
                self.deliver(task, calm=True)
        ok, seen = self.step('home', 'look', self.uid, calm=True)
        self.seen = seen
        return outcomes.problems(self, seen) if ok else ['Home could not be opened']

    def afterwards(self) -> list[str]:
        """The temporary copies expire and every message arrives once more. Nothing may change for the person."""
        for task in self.w.tasks.rows():
            self.deliver(task, calm=True)
        self.settle(2)
        self.w.expire_temporary_audio()
        return ['after the temporary audio expired: ' + problem for problem in self.check()]
