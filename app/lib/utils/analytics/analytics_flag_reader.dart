part of 'analytics_manager.dart';

extension AnalyticsFlagReader on AnalyticsManager {
  static final _refreshRevision = ValueNotifier<int>(0);
  Listenable get featureFlagRefreshes => _refreshRevision;

  // A refresh listener must inspect the new snapshot without yielding to queued work.
  Object? cachedFeatureFlagPayload(String key) {
    final adapter = AnalyticsManager._adapter;
    if (!AnalyticsManager._trackingEnabled ||
        AnalyticsManager._settledDistinctId == null ||
        adapter is! PostHogAnalyticsAdapter ||
        !adapter.isInitialized) {
      return null;
    }
    return adapter.cachedPayload(key);
  }

  // Every reload replaces the entire snapshot, even when a caller asks for just one key.
  Future<bool> _reloadFlags(AnalyticsFeatureFlagAdapter adapter) async {
    final refreshed = await adapter.reloadFeatureFlags();
    if (refreshed && identical(adapter, AnalyticsManager._adapter)) _refreshRevision.value++;
    return refreshed;
  }

  /// One fenced read per flag value: no adapter/identity, tracking off or an identity switch mid-read → null.
  Future<T?> _readFlag<T>(Future<T> Function(AnalyticsFeatureFlagAdapter adapter) read,
      {Duration timeout = AnalyticsManager._initTimeout}) async {
    final adapter = AnalyticsManager._adapter;
    if (adapter == null ||
        !adapter.isInitialized ||
        !AnalyticsManager._trackingEnabled ||
        AnalyticsManager._settledDistinctId == null) {
      return null;
    }
    if (adapter is! AnalyticsFeatureFlagAdapter) return null;
    final epoch = AnalyticsManager._identityEpoch;
    final identity = AnalyticsManager._settledDistinctId;
    try {
      final value = await read(adapter as AnalyticsFeatureFlagAdapter).timeout(timeout);
      if (epoch != AnalyticsManager._identityEpoch ||
          !identical(identity, AnalyticsManager._settledDistinctId) ||
          !AnalyticsManager._trackingEnabled) {
        return null;
      }
      return value;
    } catch (_) {
      return null;
    }
  }
}
