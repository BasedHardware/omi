#!/usr/bin/env python3.11
"""Use the production Python enum and Redis helpers against the fixture Redis server."""

import json
import sys
from pathlib import Path


if sys.version_info[:2] != (3, 11):
    raise SystemExit(f"fixture requires CPython 3.11, got {sys.version.split()[0]}")

root = Path(__file__).resolve().parents[5]
sys.path.insert(0, str(root / "backend"))

from database import redis_db
from models.users import WebhookType


mode, uid, hook_name, setting = sys.argv[1:]

if mode == "probe":
    print(json.dumps({"ready": True}))
elif mode == "write":
    hook = WebhookType[hook_name]
    status_key = f"users:{uid}:developer:webhook_status:{hook}"
    setting_key = f"users:{uid}:developer:webhook:{hook}"
    redis_db.set_user_webhook_db(uid, hook, setting)
    redis_db.enable_user_webhook_db(uid, hook)
    stored_setting = redis_db.get_user_webhook_db(uid, hook)
    enabled = redis_db.user_webhook_status_db(uid, hook)
    redis_db.r.expire(setting_key, 300)
    redis_db.r.expire(status_key, 300)
    print(json.dumps({"enabled": enabled, "setting_matches": stored_setting == setting}))
elif mode == "read":
    hook = WebhookType[hook_name]
    enabled = redis_db.user_webhook_status_db(uid, hook)
    print(json.dumps({"enabled": enabled}))
else:
    raise SystemExit(f"unknown fixture mode: {mode}")

redis_db.r.close()
