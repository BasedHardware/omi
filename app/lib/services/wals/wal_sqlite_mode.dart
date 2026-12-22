/// Test seam for the `wal_sqlite_store_off` kill switch: null (production)
/// reads the flag; true or false decides which store a foreground
/// `WalFileManager.init` uses. `test/flutter_test_config.dart` sets it so suites
/// written against the JSON files keep exercising them; SQLite suites set true.
bool? walSqliteStoreOverride;
