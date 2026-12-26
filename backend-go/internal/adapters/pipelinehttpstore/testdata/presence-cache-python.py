"""Regenerates presence-cache-python.json with Python's own cache code (synthetic ids).

Run from backend/ of a checkout at the commit to record:
    PYTHONPATH=. .venv/bin/python <this file> "$(git rev-parse HEAD)" > <json path>
Redis is replaced by a capture, so nothing is contacted.
"""
import json, sys
from database import action_items_cache as c
captured = {}
class Fake:
    def set(self, key, value, ex=None):
        captured[key] = (value, ex)
c._redis.cache_clear()
c._redis = lambda: Fake()
cases = [
    ("uid-test-1", 0, ["c-b", "c-a"], {"c-a": True}),
    ("uid-test-1", 7, ["é", "日本", "😀x", 'q"uote', "back\\slash", "tab\tx", "\x7f", "<&>", "plain"], {"日本": True, "<&>": True}),
]
out = []
for uid, version, raw_ids, linked in cases:
    ids = sorted(set(raw_ids))
    key = c.list_cache_key(uid, version, {'conversation-task-presence-v1': ids})
    result = dict.fromkeys(ids, False)
    result.update(linked)
    c.write_cached_list(key, body=result, etag='', ttl=15)
    value, ex = captured[key]
    out.append({"uid": uid, "version": version, "ids": ids, "body": result, "key": key, "value": value, "ttl": ex})
json.dump({"generated_by": "backend/database/action_items_cache.py list_cache_key and write_cached_list at origin/main " + sys.argv[1], "entries": out}, sys.stdout, indent=2, ensure_ascii=False)
print()
