"""Single-node Redis mutations for marketplace membership and rank."""

ENABLE = """
local added = redis.call('SADD', KEYS[1], ARGV[1])
if added == 1 and ARGV[3] == '1' then
    redis.call('SADD', KEYS[2], ARGV[2])
    redis.call('INCR', KEYS[3])
end
return added
"""
DISABLE = """
local removed = redis.call('SREM', KEYS[1], ARGV[1])
if removed == 1 and redis.call('SREM', KEYS[2], ARGV[2]) == 1 then
    redis.call('DECR', KEYS[3])
end
return removed
"""


def keys(uid: str, app_id: str):
    return f'users:{uid}:enabled_plugins', f'plugins:{app_id}:counted_installs', f'plugins:{app_id}:installs'
