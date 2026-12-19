"""One lever per PR. To override, add a comment in the affected YAML:
# lever-fanout: reason=incident mitigation expires=YYYY-MM-DD
"""

import datetime
import json
import re
import sys

import yaml

from prod_guard_diff import CHARTS, RUNTIME, changes, revisions

KEY = 'FIRESTORE_READ_LEVERS'


def levers(node, path=()):
    if isinstance(node, list):
        for item in node:
            yield from levers(item, path)
    elif isinstance(node, dict):
        if node.get('name') == KEY:
            yield path, json.loads(node['value'])
        for key, value in node.items():
            if key in (KEY, 'firestoreReadLevers'):
                yield path, json.loads(value['value'] if isinstance(value, dict) else value)
            else:
                yield from levers(value, (*path, key))


def override(before, after):
    for line in set(after.splitlines()) - set(before.splitlines()):
        match = re.fullmatch(r'\s*# lever-fanout: reason=\S.* expires=(\d{4}-\d\d-\d\d)\s*', line)
        if match:
            try:
                if datetime.date.fromisoformat(match[1]) >= datetime.datetime.now(datetime.timezone.utc).date():
                    return True
            except ValueError:
                continue
    return False


def check(files):
    keys = set()
    for _, before, after in files:
        old, new = (dict(levers(yaml.safe_load(text))) for text in (before, after))
        changed = set()
        for path in old.keys() | new.keys():
            left, right = old.get(path, {}), new.get(path, {})
            changed.update(
                k for k in left.keys() | right.keys() if k not in left or k not in right or left[k] != right[k]
            )
        if changed and not override(before, after):
            keys.update(changed)
    if len(keys) > 1:
        print(
            f"lever-fanout: prod FIRESTORE_READ_LEVERS changes {len(keys)} keys ({', '.join(sorted(keys))}). "
            "Change one lever key per PR so blast radius stays isolated."
        )
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(check(changes(*revisions(), *RUNTIME, CHARTS)))
