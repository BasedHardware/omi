"""SCA-11477. Run only after all install writers record tool snapshots.

Count by default. Apply once per unmarked install, then repeat until a count
reports no eligible installs. Investigate unavailable apps before enforcement.
"""

import argparse
import json
from collections import Counter

from database.marketplace_installs import grants_key
from models.app_access import CHAT_TOOLS_MARKER, legacy_access, tool_access

# Redis distinguishes a missing hash field (false) from a stored empty list.
_APPLY = """
if redis.call('SISMEMBER', KEYS[1], ARGV[1]) == 0 then return -1 end
local current = redis.call('HGET', KEYS[2], ARGV[1])
if (current or '') ~= ARGV[2] then return 0 end
redis.call('HSET', KEYS[2], ARGV[1], ARGV[3])
return 1
"""


def snapshot(redis, lookup, *, apply=False):
    counts = Counter()
    unavailable = set()
    seen = set()
    for key in redis.scan_iter(match='users:*:enabled_plugins', count=500):
        # SCAN may repeat keys while Redis resizes. Keep count-only totals accurate.
        if key in seen:
            continue
        seen.add(key)
        uid = key.decode()[len('users:') : -len(':enabled_plugins')]
        for member in redis.smembers(key):
            app_id = member.decode()
            for _ in range(3):
                raw = redis.hget(grants_key(uid), member)
                grant = set(json.loads(raw)) if raw is not None else set()
                if CHAT_TOOLS_MARKER in grant:
                    counts['marked'] += 1
                    break
                app = lookup(app_id, uid)
                if not app or app.get('disabled'):
                    unavailable.add(app_id)
                    counts['unavailable'] += 1
                    break
                tools = tool_access(app)
                source = 'missing' if raw is None else 'nonempty' if grant else 'empty'
                if apply:
                    base = legacy_access(app) if raw is None else grant
                    updated = json.dumps(sorted(base | tools))
                    result = redis.eval(_APPLY, 2, key, grants_key(uid), member, raw or b'', updated)
                    if result == 0:
                        continue
                    if result == -1:
                        counts['removed'] += 1
                        break
                counts['applied' if apply else 'eligible'] += 1
                counts[source + ('_with_tools' if len(tools) > 1 else '_zero_tools')] += 1
                break
            else:
                counts['retry'] += 1
    return dict(counts), sorted(unavailable)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=['count', 'apply'], default='count')
    args = parser.parse_args()
    import firebase_admin
    from utils.env_loader import firebase_admin_options

    firebase_admin.initialize_app(options=firebase_admin_options())
    from database.redis_db import r
    from utils.apps import get_available_app_by_id

    counts, unavailable = snapshot(r, get_available_app_by_id, apply=args.mode == 'apply')
    for app_id in unavailable:
        print(json.dumps({'unavailable_app': app_id}))
    print(json.dumps({'mode': args.mode, 'counts': counts}))


if __name__ == '__main__':
    main()
