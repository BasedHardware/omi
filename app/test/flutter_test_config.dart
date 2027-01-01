import 'dart:async';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/wals/wal_sqlite_mode.dart';

Future<void> testExecutable(FutureOr<void> Function() testMain) async {
  // Suites written against wals.json keep the JSON index unless the run opts
  // every suite into wal_index.sqlite (--dart-define=OMI_TEST_WAL_SQLITE_STORE=true).
  // SQLite suites set the override themselves.
  walSqliteStoreOverride = const bool.fromEnvironment('OMI_TEST_WAL_SQLITE_STORE');
  // Let suites register a specialized binding before installing the shared
  // method-channel fake. Tests run only after testMain returns.
  await testMain();
  TestWidgetsFlutterBinding.ensureInitialized();
  TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
    const MethodChannel('com.omi/live_wal_receipt_durability'),
    (call) async {
      if (call.method != 'syncDirectory') {
        throw MissingPluginException('Unsupported live WAL durability method: ${call.method}');
      }
      return null;
    },
  );
}
