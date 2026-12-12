"""Run the production Python definitions without importing backend services.

Regenerate here with python3 generate.py > ../../../docs/contracts/testdata/webhook-settings.json
"""

from __future__ import annotations

import ast
import json
import time
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from unittest.mock import Mock


def load(file, *names):
    path = Path(__file__).resolve().parents[4] / "backend" / file
    tree = ast.parse(path.read_text(), filename=str(path))
    tree.body = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef)) and n.name in names]
    assert len(tree.body) == len(names)
    exec(compile(tree, str(path), "exec"), globals())


load("models/users.py", "WebhookType", "webhook_url_from_setting")
load(
    "database/redis_db.py",
    "set_user_webhook_db",
    "get_user_webhook_db",
    "enable_user_webhook_db",
    "disable_user_webhook_db",
    "user_webhook_status_db",
)
load("utils/webhooks.py", "get_audio_bytes_webhook_seconds")
load("database/webhook_health.py", "record_dev_webhook_success", "record_dev_webhook_failure", "enqueue_dev_webhook_dlq")

r = Mock()
_HEALTH_TTL = _DLQ_MAX = _DLQ_TTL = _DEV_FAILURE_THRESHOLD = 1
_get_dev_failure_script = Mock(return_value=Mock(return_value=0))
uid = "test:ü"


def keys(kind):
    set_user_webhook_db(uid, kind, "raw")
    setting, value = r.set.call_args.args
    assert value == "raw"
    r.get.return_value = value.encode()
    assert get_user_webhook_db(uid, kind) == value
    r.get.assert_called_with(setting)
    enable_user_webhook_db(uid, kind)
    status, enabled = r.set.call_args.args
    disable_user_webhook_db(uid, kind)
    disabled_key, disabled = r.set.call_args.args
    assert disabled_key == status
    user_webhook_status_db(uid, kind)
    r.get.assert_called_with(status)
    record_dev_webhook_success(uid, kind)
    health = r.hset.call_args.args[0]
    record_dev_webhook_failure(uid, kind, 500, "error")
    assert _get_dev_failure_script.return_value.call_args.kwargs["keys"] == [health]
    return dict(setting=setting, status=status, enabled=enabled, disabled=disabled, health=health)


def dlq(user):
    enqueue_dev_webhook_dlq(uid=user, webhook_name="test", webhook_url="", status_code=500, error="")
    return r.lpush.call_args.args[0]


def status(value):
    r.get.return_value = None if value is None else value.encode()
    return dict(value=value, enabled=user_webhook_status_db(uid, WebhookType.audio_bytes))


def setting(kind, value):
    r.get.return_value = None if value is None else value.encode()
    raw = get_user_webhook_db(uid, kind)
    endpoint = webhook_url_from_setting(kind, raw)
    seconds = None
    if kind == WebhookType.audio_bytes:
        r.get.side_effect = [b"true", r.get.return_value]
        seconds = get_audio_bytes_webhook_seconds(uid)
        r.get.side_effect = None
    return dict(kind=kind.value, value=value, endpoint=endpoint, seconds=seconds)


audio = WebhookType.audio_bytes
values = [
    None, "", "  ", ",5", "https://example.org", "x,", "x,0", "x,-2", "x, +1_2 ", "x,１２",
    "x,999999999999999999999", "x,3,4", "x,1__2", "x,1_", "x,no", '{"url":"x","seconds":9}',
]
print(json.dumps(dict(
    uid=uid,
    keys={k.value: dict(raw=keys(k.value), enum=keys(k)) for k in WebhookType},
    dlq=dlq(uid),
    unknown=dlq(""),
    statuses=[status(v) for v in (None, "", "true", "false", "True", "1", " true ")],
    settings=[setting(k, " \u001chttps://example.org/path,7\t") for k in WebhookType]
    + [setting(audio, v) for v in values]
    + [setting(WebhookType.memory_created, values[-1])],
), indent=2))
