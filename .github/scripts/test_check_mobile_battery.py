#!/usr/bin/env python3
"""Unit tests for check_mobile_battery.py (SCA-9455).

Each rule fires on the defect it targets and stays quiet on the sanctioned
shape; the allowlist only lets an exception stay at or below its reviewed count.
"""

from __future__ import annotations

import unittest

from check_mobile_battery import check, find_hits

SERVICE = "app/lib/services/wals/x.dart"
PAGE = "app/lib/pages/x/page.dart"
BANNED = ["walRowKey", "_nameKey"]


def rules(text: str, path: str = SERVICE) -> dict[str, list[int]]:
    return find_hits(text, path, BANNED)


class IsolateClosureTest(unittest.TestCase):
    def test_closure_in_sqlite_worker_arguments_fails(self):
        # The #28814/#28876 shape: a closure rides along in the worker message.
        text = """
class WalFileManager {
  static Future<int> commit(Delta delta) =>
      _sqliteIsolate<int>(WalSqliteOp.commit, path, [changes, removals, () => delta.changed.length]);
}
"""
        self.assertEqual(rules(text)["isolate-closure"], [4])

    def test_plain_data_sqlite_message_passes(self):
        text = """
class WalFileManager {
  static Future<int> commit() => _sqliteIsolate<int>(WalSqliteOp.commit, path, [changes, removals, expected]);
}
"""
        self.assertNotIn("isolate-closure", rules(text))

    def test_function_literal_to_off_ui_isolate_fails(self):
        self.assertEqual(rules("Future<int> f(String s) => offUiIsolate(() => s.length, size: 1, threshold: 0);\n")
                         ["isolate-closure"], [1])

    def test_top_level_or_imported_function_to_compute_passes(self):
        text = """
int _count(List<int> rows) => rows.length;
Future<int> a(List<int> rows) => compute(_count, rows);
Future<int> b(List<int> rows) => compute(importedDecoder, rows);
Future<int> c() => Isolate.run(Updater.new);
"""
        self.assertNotIn("isolate-closure", rules(text))

    def test_local_function_value_fails(self):
        text = """
Future<int> census(List<int> rows) {
  final scan = () => rows.length;
  return Isolate.run(scan);
}
"""
        self.assertEqual(rules(text)["isolate-closure"], [4])

    def test_persistent_isolate_request_with_closure_fails(self):
        text = """
final worker = PersistentIsolate('w', handle);
Future<void> send(Object big) => worker.request<void>([1, () => big]);
"""
        self.assertEqual(rules(text)["isolate-closure"], [3])

    def test_strings_and_comments_are_ignored(self):
        self.assertNotIn("isolate-closure", rules("// offUiIsolate(() => x)\nconst s = 'compute(() => 1)';\n"))


class UiSyncFileIoTest(unittest.TestCase):
    def test_sync_listing_in_page_fails(self):
        self.assertEqual(rules("void f(Directory d) { d.listSync(); }\n", PAGE)["ui-sync-file-io"], [1])

    def test_sync_call_in_provider_file_fails(self):
        path = "app/lib/foo/thing_provider.dart"
        self.assertEqual(rules("int f(File f) => f.lengthSync();\n", path)["ui-sync-file-io"], [1])

    def test_sync_call_in_service_is_out_of_scope(self):
        self.assertNotIn("ui-sync-file-io", rules("void f(Directory d) { d.listSync(); }\n"))


class PeriodicTest(unittest.TestCase):
    def test_periodic_in_class_without_lifecycle_fails(self):
        # The hidden 10 s refresh: nothing stops it while the phone is locked.
        text = """
class SyncPoller {
  Timer? _t;
  void start() { _t = Timer.periodic(const Duration(seconds: 10), (_) => refresh()); }
}
"""
        self.assertEqual(rules(text)["periodic-without-pause"], [4])

    def test_periodic_in_lifecycle_aware_class_passes(self):
        text = """
class Refresher with WidgetsBindingObserver {
  Timer? _t;
  void start() { _t ??= Timer.periodic(const Duration(seconds: 15), (_) => tick()); }
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state != AppLifecycleState.resumed) _t?.cancel();
  }
}
"""
        self.assertNotIn("periodic-without-pause", rules(text))

    def test_top_level_periodic_fails(self):
        self.assertEqual(rules("void boot() { Stream.periodic(const Duration(seconds: 5)); }\n")
                         ["periodic-without-pause"], [1])


class HotPathTest(unittest.TestCase):
    def test_json_and_hash_in_hot_path_fail(self):
        text = """
class Index {
  @hotPath
  String? lookup(String name) {
    final key = sha256.convert(utf8.encode(jsonEncode([name]))).toString();
    return _keys[key];
  }

  String save(Object o) => jsonEncode(o);
}
"""
        self.assertEqual(rules(text)["hot-path-work"], [5, 5])

    def test_banned_key_builder_in_hot_path_fails(self):
        text = """
extension on Ledger {
  @hotPath
  Set<String> shadowKeys() => {for (final w in rows) walRowKey(w)};
  ({int a, int b})? find(String n) => Index._nameKey(n);
}
"""
        self.assertEqual(rules(text)["hot-path-work"], [4])

    def test_record_return_type_hot_path_is_found(self):
        text = """
class Index {
  @hotPath
  ({int wait, int at})? lookup(String name) {
    return _byName[name] ?? Index._nameKey(name);
  }
}
"""
        self.assertEqual(rules(text)["hot-path-work"], [5])


class AllowlistTest(unittest.TestCase):
    SOURCE = {SERVICE: "class P {\n  void a() { Timer.periodic(d, (_) {}); }\n}\n"}

    def entry(self, count: int, reason: str = "bounded") -> dict:
        return {"entries": [{"rule": "periodic-without-pause", "path": SERVICE, "count": count, "reason": reason}]}

    def test_new_hit_without_entry_fails_naming_the_line_and_the_fix(self):
        errors, _ = check(self.SOURCE, {"entries": []})
        self.assertEqual(len(errors), 1)
        self.assertIn("periodic-without-pause: 1 hit(s) (line 2), allowlisted 0", errors[0])
        self.assertIn("didChangeAppLifecycleState", errors[0])

    def test_reviewed_entry_passes(self):
        self.assertEqual(check(self.SOURCE, self.entry(1))[0], [])

    def test_stale_entry_must_be_lowered(self):
        errors, _ = check(self.SOURCE, self.entry(2))
        self.assertIn("lower the count", errors[0])

    def test_entry_needs_a_reason(self):
        errors, _ = check(self.SOURCE, self.entry(1, reason=" "))
        self.assertIn("needs a reason", errors[0])

    def test_removed_hot_path_annotation_fails(self):
        source = {SERVICE: "class Index {\n  String? lookup(String n) => _m[n];\n}\n"}
        errors, _ = check(source, {"entries": [], "hot_paths": [f"{SERVICE} Index.lookup"]})
        self.assertIn("must keep its @hotPath annotation", errors[0])


if __name__ == "__main__":
    unittest.main()
