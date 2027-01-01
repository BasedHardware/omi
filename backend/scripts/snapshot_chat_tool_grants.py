"""One-time SCA-11477 cutover. Run from backend with python -m scripts.snapshot_chat_tool_grants.

Release must verify readable renewal in both stores first. Freeze catalog (including
drafts and discovery), viewer roles and install writes through capture, apply and
deployment. Run capture FILE on a protected volume. Check counts and obtain David's
approval before proceeding if unchanged tools would require confirmation (including
missing/empty grants). Run apply FILE only on the completed snapshot. Retry with
the SAME file under the freeze. Resolve conflicts before switching traffic. Retire
old writers before unfreezing. Delete the private snapshot after verification.
"""

import argparse
import json
import os
from collections import Counter

from database.marketplace_installs import grants_key
from models.app_access import requested_access

SNAPSHOT = 'migration:chat_tools_v1'

# Never recreate removed grants or replace a renewal. Replays see the saved result.
_APPLY = """
if redis.call('SISMEMBER', KEYS[1], ARGV[1]) == 0 then return 0 end
local current = redis.call('HGET', KEYS[2], ARGV[1])
if current == ARGV[3] then return 1 end
if current ~= ARGV[2] then return 0 end
redis.call('HSET', KEYS[2], ARGV[1], ARGV[3])
return 1
"""


def capture(redis, lookup, output):
    counts = Counter()
    for key in redis.scan_iter(match='users:*:enabled_plugins'):
        uid = key.decode()[len('users:') : -len(':enabled_plugins')]
        for member in redis.smembers(key):
            app_id = member.decode()
            raw = redis.hget(grants_key(uid), member)
            grant = set(json.loads(raw)) if raw else set()
            if SNAPSHOT in grant or any(item.startswith('chat_tool:') for item in grant):
                continue
            app = lookup(app_id, uid)
            if not app:
                counts['unavailable'] += 1
            tools = sorted(item for item in requested_access(app or {}) if item.startswith('chat_tool:'))
            if not grant:
                if tools:
                    counts['empty_with_tools' if raw else 'missing_with_tools'] += 1
                continue
            counts['with_tools' if tools else 'zero_tools'] += 1
            output.write(json.dumps([uid, app_id, raw.decode(), tools]) + '\n')
    return counts


def apply_snapshot(redis, source):
    conflicts = 0
    for line in source:
        uid, app_id, raw, tools = json.loads(line)
        updated = json.dumps(sorted(set(json.loads(raw)) | {SNAPSHOT} | set(tools)))
        if not redis.eval(_APPLY, 2, f'users:{uid}:enabled_plugins', grants_key(uid), app_id, raw, updated):
            conflicts += 1
    if conflicts:
        raise RuntimeError(f'{conflicts} changed installs. Stop rollout.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['capture', 'apply'])
    parser.add_argument('file')
    args = parser.parse_args()
    from database.redis_db import r

    if args.action == 'capture':
        from utils.apps import get_available_app_by_id

        os.umask(0o077)
        partial = args.file + '.partial'
        with open(partial, 'x') as output:
            counts = capture(r, get_available_app_by_id, output)
        os.link(partial, args.file)
        os.unlink(partial)
        print(dict(counts))
    else:
        with open(args.file) as source:
            apply_snapshot(r, source)


if __name__ == '__main__':
    main()
