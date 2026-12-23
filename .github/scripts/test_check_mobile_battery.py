#!/usr/bin/env python3
"""Unit tests for check_mobile_battery.py (SCA-9455).

Each rule fires on the defect it targets and stays quiet on the sanctioned
shape; the allowlist only lets an exception stay at or below its reviewed count.
"""

from __future__ import annotations

import time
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

    def test_three_deep_type_arguments_fail(self):
        # A list nested three deep closed after two levels before, which hid the call.
        compute = "Future<int> f(Map<String, List<int>> m) => compute<Map<String, List<int>>>(() => m.length, m);\n"
        request = (
            "final worker = PersistentIsolate('w', handle);\n"
            "Future<void> send(Object big) => worker.request<Map<String, List<int>>>([() => big]);\n"
        )
        self.assertEqual(rules(compute)["isolate-closure"], [1])
        self.assertEqual(rules(request)["isolate-closure"], [2])

    def test_long_unterminated_type_arguments_finish_quickly(self):
        # A long '<' run with no closing '>' must not send the matcher into heavy backtracking.
        start = time.perf_counter()
        self.assertNotIn("isolate-closure", rules("Future<void> f() => compute<" + "<" * 60000))
        self.assertLess(time.perf_counter() - start, 5)


class UiSyncFileIoTest(unittest.TestCase):
    def test_sync_listing_in_page_fails(self):
        self.assertEqual(rules("void f(Directory d) { d.listSync(); }\n", PAGE)["ui-sync-file-io"], [1])

    def test_sync_call_in_provider_file_fails(self):
        path = "app/lib/foo/thing_provider.dart"
        self.assertEqual(rules("int f(File f) => f.lengthSync();\n", path)["ui-sync-file-io"], [1])

    def test_sync_call_in_service_is_out_of_scope(self):
        path = "app/lib/services/notifications/x.dart"
        self.assertNotIn("ui-sync-file-io", rules("void f(Directory d) { d.listSync(); }\n", path))

    def test_sync_call_in_wal_and_capture_services_fails(self):
        # The WAL and capture services run on the UI isolate (M8: 91.7% of the foreground main thread).
        for path in ("app/lib/services/wals/local_wal_sync.dart", "app/lib/services/capture/capture_controller.dart"):
            self.assertEqual(rules("bool f(File f) => f.existsSync();\n", path)["ui-sync-file-io"], [1])


class Sqlite3ImportTest(unittest.TestCase):
    def test_sqlite3_import_fails_anywhere(self):
        text = "import 'package:flutter/widgets.dart';\nimport 'package:sqlite3/sqlite3.dart';\n"
        self.assertEqual(rules(text)["sqlite3-import"], [2])

    def test_other_imports_and_mentions_pass(self):
        text = "import 'package:sqflite/sqflite.dart';\n// package:sqlite3/ is for workers\nconst s = 'package:sqlite3/';\n"
        self.assertNotIn("sqlite3-import", rules(text))


class ProxyHookAllowanceTest(unittest.TestCase):
    def test_proxy_hook_notify_allowance_fails(self):
        text = """
class DetailProvider extends ChangeNotifier {
  // omi-perf-allow: proxy-hook-notify -- page derives from upstream
  void setProviders(AppProvider app) { notifyListeners(); }
}
"""
        self.assertEqual(rules(text)["proxy-hook-allowance"], [3])

    def test_other_allowances_pass(self):
        text = "// omi-perf-allow: sync-file-io -- worker isolate only\nvoid f() {}\n"
        self.assertNotIn("proxy-hook-allowance", rules(text))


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

    def test_lifecycle_check_inside_the_callback_still_fails(self):
        # The live episode page shape: the callback returns early off-screen, but still fires every 15 s.
        text = """
class LiveEpisodePageState {
  Timer? _refresh;
  void start() {
    _refresh = Timer.periodic(const Duration(seconds: 15), (_) {
      if (WidgetsBinding.instance.lifecycleState != AppLifecycleState.resumed) return;
      reload();
    });
  }
}
"""
        self.assertEqual(rules(text)["periodic-without-pause"], [5])

    def test_handler_that_cancels_through_a_method_passes(self):
        text = """
class Poll {
  Timer? _timer;
  void arm() { _timer = Timer.periodic(interval, (_) => tick()); }
  void stop() { _timer?.cancel(); _timer = null; }
  void onLifecycle(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) { arm(); } else { stop(); }
  }
}
"""
        self.assertNotIn("periodic-without-pause", rules(text))

    def test_handler_that_cancels_another_timer_fails(self):
        text = """
class Two with WidgetsBindingObserver {
  Timer? _a;
  Timer? _b;
  void start() {
    _a = Timer.periodic(d, (_) {});
    _b = Timer.periodic(d, (_) {});
  }
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) => _a?.cancel();
}
"""
        self.assertEqual(rules(text)["periodic-without-pause"], [7])

    def test_conditional_assignment_is_followed_to_its_field(self):
        text = """
class Words {
  Timer? _report;
  void sync() {
    _report?.cancel();
    _report = active ? Timer.periodic(every, (_) => report()) : null;
  }
  void onLifecycle(AppLifecycleState state) => sync();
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
