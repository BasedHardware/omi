"""One lane of journeys in a clean child process: ``run.py`` starts several and reads one JSON line per journey."""

from __future__ import annotations

import argparse
from contextlib import suppress
import json
from pathlib import Path
import shutil
import time
import traceback

from testing.hermetic_network import block_outbound_network
from testing.lifecycle_sim.journey import Journey, Plan
from testing.lifecycle_sim.preflight import preflight
from testing.lifecycle_sim.world import World


def travel(world: World, plan: Plan, keep: Path) -> dict:
    """Run one journey and say what broke. Every story stays in ``stories``, the logs of a broken one in ``keep``."""
    started = time.monotonic()
    story: list[str] = []
    problems, surprises, facts = [], [], ''
    try:
        world.reset()
        journey = Journey(world, plan, lambda *line: story.append(' '.join(str(word)[:300] for word in line)))
        facts = journey.describe()
        problems, surprises = journey.run(), list(dict.fromkeys(journey.surprises))
    except Exception as error:
        traceback.print_exc()
        problems = [f'the bench itself failed: {type(error).__name__}: {str(error)[:300]}']
    text = '\n'.join([facts, *story, *problems, *surprises]) + '\n'
    told = world.root / 'stories'
    told.mkdir(exist_ok=True)
    (told / f'{keep.name}.txt').write_text(text)
    if problems or surprises:
        keep.mkdir(parents=True, exist_ok=True)
        (keep / 'story.txt').write_text(text)
        with suppress(Exception):  # the state helps a reader; losing it must not hide the finding
            state = {'documents': world.step('home', 'rows', journey.uid), 'session log': world.go_rows(journey.uid)}
            state['queues'] = world.step('home', 'queue_rows')
            state |= {'tasks': world.tasks.rows(), 'home': getattr(journey, 'seen', None)}
            (keep / 'state.json').write_text(json.dumps(state, indent=1, default=str))
        for name in ('steps.log', 'go.log'):
            shutil.copy(world.root / name, keep / name)
    return {
        'seed': plan.seed,
        'name': plan.name,
        'facts': facts,
        'seconds': round(time.monotonic() - started, 1),
        'problems': problems,
        'surprises': surprises,
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('root', type=Path)
    parser.add_argument('go_binary', type=Path)
    parser.add_argument('database_url')
    parser.add_argument('--plans', required=True, help='JSON list of plans to run first')
    parser.add_argument('--seeds', type=int, nargs=2, metavar=('FIRST', 'STEP'), required=True)
    parser.add_argument('--until', type=float, required=True, help='start no new journey after this time')
    parser.add_argument('--everything', action='store_true', help='also random plans that may meet an open bug')
    args = parser.parse_args()
    preflight(args.root)
    with block_outbound_network():
        world = World(args.root, args.go_binary, args.database_url)
        world.start()
        try:
            for fixed in json.loads(args.plans):
                plan = Plan(**fixed)
                print(json.dumps(travel(world, plan, args.root / 'broken' / (plan.name or str(plan.seed)))), flush=True)
            seed, step = args.seeds
            while time.time() < args.until:
                if not args.everything and Journey(world, Plan(seed), print).may_meet_an_open_bug():
                    seed += step
                    continue
                print(json.dumps(travel(world, Plan(seed), args.root / 'broken' / str(seed))), flush=True)
                seed += step
        finally:
            world.close()


if __name__ == '__main__':
    main()
