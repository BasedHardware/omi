part of 'analytics_manager.dart';

/// A finished Omi flag reload: the settled identity it was for, whether it succeeded, and when.
typedef FlagReload = ({String identity, bool ok, DateTime at});

/// The last finished reload ([AnalyticsManager.flagReloads]), and the one running with its identity.
/// Concurrent reloads for one identity share a request, so a gate can follow another's answer.
final ValueNotifier<FlagReload?> _flagReloads = ValueNotifier(null);
Future<bool>? _reloadInFlight;
String? _reloadInFlightFor;

void _resetFlagReloads() {
  _flagReloads.value = null;
  _reloadInFlight = null;
  _reloadInFlightFor = null;
}

extension AnalyticsFlagReader on AnalyticsManager {
  /// Synchronous reads use the same settled-identity fence as async flag reads.
  bool refactorClientsEnabled(String key) {
    final adapter = AnalyticsManager._adapter;
    if (adapter == null ||
        !adapter.isInitialized ||
        !AnalyticsManager._trackingEnabled ||
        AnalyticsManager._settledDistinctId == null ||
        adapter is! AnalyticsBooleanFlagAdapter) {
      return false;
    }
    final epoch = AnalyticsManager._identityEpoch;
    final identity = AnalyticsManager._settledDistinctId;
    try {
      final enabled = (adapter as AnalyticsBooleanFlagAdapter).isBooleanFeatureEnabledCached(key);
      return enabled &&
          epoch == AnalyticsManager._identityEpoch &&
          identical(identity, AnalyticsManager._settledDistinctId) &&
          AnalyticsManager._trackingEnabled;
    } catch (_) {
      return false;
    }
  }

  /// Reloads the account's flags, joining a reload already running for the same identity, and
  /// publishes the outcome on [AnalyticsManager.flagReloads] while that identity is still settled.
  Future<bool> _sharedReload(AnalyticsFeatureFlagAdapter adapter) {
    final identity = AnalyticsManager._settledDistinctId;
    final running = _reloadInFlight;
    // Only a reload for the identity settled now: one started for the previous account is not joined.
    if (running != null && _reloadInFlightFor == identity) return running;
    late final Future<bool> reload;
    reload = () async {
      var ok = false;
      try {
        ok = await adapter.reloadFeatureFlags();
      } catch (_) {}
      if (identical(_reloadInFlight, reload)) _reloadInFlight = _reloadInFlightFor = null;
      if (identity != null && identical(identity, AnalyticsManager._settledDistinctId)) {
        _flagReloads.value = (identity: identity, ok: ok, at: DateTime.now());
      }
      return ok;
    }();
    _reloadInFlight = reload;
    _reloadInFlightFor = identity;
    return reload;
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
