part of 'analytics_manager.dart';

extension AnalyticsFlagReader on AnalyticsManager {
  // Opting out never settles an SDK identity. Use a separate reader that cannot stamp exposures.
  static final _flagIdentity = ValueNotifier<String?>(null);
  static OmiFlagReader? _privateFlags;
  static OmiFlagsApi _flagsApi = const OmiFlagsApi();

  @visibleForTesting
  static void setFlagsApiForTesting(OmiFlagsApi api) => _flagsApi = api;

  static Future<Map<String, OmiFlag>?> _fetchFlags() async => switch (await _flagsApi.getClientFlags()) {
        ApiSuccess(:final data) => {
            for (final f in data) f.key: (enabled: f.enabled, variant: f.variant, payloadJson: f.payloadJson),
          },
        // Failed refreshes keep this account's last Omi answers; missing keys use caller defaults.
        ApiFailure() => null,
      };

  static void _syncFlagIdentity() {
    final owner =
        AnalyticsManager._trackingEnabled ? AnalyticsManager._settledDistinctId : AnalyticsManager._boundIdentity;
    final usePrivateReader = !AnalyticsManager._trackingEnabled && owner != null;
    if (owner == _flagIdentity.value) {
      if (usePrivateReader == (_privateFlags != null)) return;
      // The same account switched readers. Consumers need a fresh request.
      _flagIdentity.value = null;
    }
    _privateFlags = usePrivateReader ? OmiFlagReader(omiFlags: _fetchFlags) : null;
    _flagIdentity.value = owner;
  }

  static final _refreshRevision = ValueNotifier<int>(0);
  Listenable get featureFlagRefreshes => _refreshRevision;

  // Every reload replaces the entire snapshot, even when a caller asks for just one key.
  Future<bool> _reloadFlags(AnalyticsFeatureFlagAdapter adapter) async {
    final refreshed = await adapter.reloadFeatureFlags();
    if (refreshed && identical(adapter, _flagReader)) _refreshRevision.value++;
    return refreshed;
  }

  AnalyticsFeatureFlagAdapter? get _flagReader {
    if (!AnalyticsManager._trackingEnabled) return _privateFlags;
    final adapter = AnalyticsManager._adapter;
    if (adapter == null || !adapter.isInitialized || AnalyticsManager._settledDistinctId == null) return null;
    return adapter is AnalyticsFeatureFlagAdapter ? adapter as AnalyticsFeatureFlagAdapter : null;
  }

  Future<T?> _readFlag<T>(Future<T> Function(AnalyticsFeatureFlagAdapter adapter) read,
      {Duration timeout = AnalyticsManager._initTimeout}) async {
    final adapter = _flagReader;
    if (adapter == null) return null;
    final epoch = AnalyticsManager._identityEpoch;
    try {
      final value = await read(adapter).timeout(timeout);
      return epoch == AnalyticsManager._identityEpoch && identical(adapter, _flagReader) ? value : null;
    } catch (_) {
      return null;
    }
  }
}
