"""A plugin must not save a sign-in to a local file while its Redis is down.

The first Redis call after a restart used to fall back to files when Redis was
unreachable. The next call read Redis, so a user who had just signed in was told
the app was not connected.

Standard library only; redis is a stand-in.

Run: python3 plugins/test_plugin_storage_outage.py
"""

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType
from unittest.mock import patch

STORES = {
    "omi-whoop-app": ("store_whoop_tokens", ("u1", "access", "refresh", "2030-01-01T00:00:00Z")),
    "omi-google-calendar-app": ("store_google_tokens", ("u1", "access", "refresh", "2030-01-01T00:00:00Z")),
    "omi-notion-app": ("store_notion_tokens", ("u1", "access", "workspace", "Workspace", "bot")),
    "omi-twitter-chat-tools-app": (
        "store_twitter_tokens",
        ("u1", "access", "refresh", "2030-01-01T00:00:00Z", "name", "1"),
    ),
    "omi-linear-app": ("store_linear_tokens", ("u1", "access", "refresh", 1893456000)),
    "omi-hive-app": ("store_hive_credentials", ("u1", "key", "hive-user")),
    "omi-dropbox-app": ("store_dropbox_tokens", ("u1", "access", "refresh", "2030-01-01T00:00:00Z")),
}


class FakeRedis:
    def __init__(self):
        self.up = False
        self.data = {}

    def ping(self):
        if not self.up:
            raise ConnectionError("Redis is down")

    def set(self, key, value, **kwargs):
        self.ping()
        self.data[key] = value

    def setex(self, key, _seconds, value):
        self.set(key, value)

    def expire(self, key, _seconds):
        self.ping()


class StorageOutageTests(unittest.TestCase):
    def store(self, app, server, data_dir, env):
        redis = ModuleType("redis")
        redis.from_url = lambda url, **kwargs: server
        path = Path(__file__).resolve().parent / app / "db.py"
        spec = importlib.util.spec_from_file_location(f"{app.replace('-', '_')}_db", path)
        db = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"redis": redis}):
            spec.loader.exec_module(db)
        for name, value in list(vars(db).items()):
            if name.endswith("_FILE") and isinstance(value, str):
                setattr(db, name, str(Path(data_dir) / Path(value).name))
        db.DATA_DIR = data_dir
        name, args = STORES[app]

        def save():
            with patch.dict(os.environ, env, clear=True), patch("builtins.print"):
                getattr(db, name)(*args)

        return save

    def test_sign_in_fails_while_redis_is_down_and_works_afterwards(self):
        for app in STORES:
            with self.subTest(app=app), tempfile.TemporaryDirectory() as data_dir:
                server = FakeRedis()
                save = self.store(app, server, data_dir, {"REDIS_URL": "redis://test"})
                for _ in range(2):
                    with self.assertRaises(ConnectionError):
                        save()
                self.assertEqual(os.listdir(data_dir), [])

                server.up = True
                save()
                self.assertEqual(len(server.data), 1)

    def test_files_are_still_used_without_redis(self):
        for app in STORES:
            with self.subTest(app=app), tempfile.TemporaryDirectory() as data_dir:
                self.store(app, FakeRedis(), data_dir, {})()
                self.assertTrue(os.listdir(data_dir))


if __name__ == "__main__":
    unittest.main()
