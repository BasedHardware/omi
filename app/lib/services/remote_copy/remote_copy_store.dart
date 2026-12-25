import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';

import 'package:omi/backend/http/api_fallback.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/l10n/remote_copy_overrides.g.dart';
import 'package:omi/services/remote_copy/remote_copy.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// Keeps [RemoteCopy.active] equal to the signed-in account's `mobile-remote-copy` payload.
///
/// The payload is read from the flag snapshot whenever it refreshes and kept on this phone for the
/// next launch. A lookup never waits on the network: until a payload is known, and for everything a
/// payload does not name, the built-in message shows. Another account or analytics turned off clears it.
abstract final class RemoteCopyStore {
  static const cacheKey = 'remoteCopyPayloadV1';

  /// Debug builds only: `--dart-define=OMI_REMOTE_COPY=<payload JSON>` shows a payload without a flag rule.
  static const _debugPayload = String.fromEnvironment('OMI_REMOTE_COPY');

  static bool _started = false;

  /// Tests read the fallback events here instead of the analytics queue.
  @visibleForTesting
  static void Function(String, Map<String, String>)? debugFallbackSink;
  static String? _cacheOwner;
  static String? _cachedText;
  static String? _askedFor;

  /// Called once at startup, after preferences have loaded.
  static void start() {
    if (_started) return;
    _started = true;
    if (kDebugMode && _debugPayload.isNotEmpty) {
      _install('debug', _debugPayload);
      return;
    }
    RemoteCopy.onExposure = _recordExposure;
    _restore(SharedPreferencesUtil().uid);
    AnalyticsManager.settledIdentity.addListener(_identityChanged);
    AnalyticsManager().featureFlagRefreshes.addListener(_flagsRefreshed);
    AppLifecycleListener(onResume: _askOnce); // the binding keeps it for the life of the process
    _identityChanged();
  }

  @visibleForTesting
  static void debugReset() {
    if (_started) {
      AnalyticsManager.settledIdentity.removeListener(_identityChanged);
      AnalyticsManager().featureFlagRefreshes.removeListener(_flagsRefreshed);
    }
    _started = false;
    _cacheOwner = _cachedText = _askedFor = null;
    RemoteCopy.active = null;
    RemoteCopy.onExposure = null;
    debugFallbackSink = null;
  }

  static void _restore(String uid) {
    final prefs = SharedPreferencesUtil();
    if (uid.isEmpty || !prefs.getBool('product_analytics_enabled', defaultValue: true)) return;
    try {
      final cached = jsonDecode(prefs.getString(cacheKey));
      if (cached is! Map || cached['uid'] is! String || cached['payload'] is! String) return;
      _cacheOwner = cached['uid'] as String;
      _cachedText = cached['payload'] as String;
      if (_cacheOwner == uid) _install(uid, jsonDecode(_cachedText!));
    } catch (_) {
      // No readable cache: built-in copy until the flag snapshot answers.
    }
  }

  static RemoteCopy _install(String uid, Object? payload) {
    final copy = RemoteCopy.parse(payload, uid: uid, catalog: remoteCopyCatalog);
    RemoteCopy.active = copy.isEmpty ? null : copy;
    return copy;
  }

  static void _forget() {
    _cacheOwner = _cachedText = null;
    unawaited(SharedPreferencesUtil().remove(cacheKey));
  }

  static void _identityChanged() {
    final identity = AnalyticsManager.settledIdentity.value;
    if (identity == null) {
      // Signed out, switching account or analytics off. At launch nothing was settled yet and this does not fire.
      if (_askedFor != null || !AnalyticsManager.trackingEnabled) RemoteCopy.active = null;
      if (!AnalyticsManager.trackingEnabled) _forget();
      _askedFor = null;
      return;
    }
    if (RemoteCopy.active?.owner != identity) RemoteCopy.active = null;
    if (_cacheOwner != null && _cacheOwner != identity) _forget();
    if (RemoteCopy.active == null && _cacheOwner == identity) _restore(identity);
    _askOnce();
  }

  /// One flag refresh per account per launch, and only with the app open, so a background launch adds no request.
  static void _askOnce() {
    final identity = AnalyticsManager.settledIdentity.value;
    if (identity == null || identity != SharedPreferencesUtil().uid || _askedFor == identity) return;
    if (WidgetsBinding.instance.lifecycleState != AppLifecycleState.resumed) return;
    _askedFor = identity;
    unawaited(AnalyticsManager().reloadFeatureFlags());
  }

  static Future<void> _flagsRefreshed() async {
    final identity = AnalyticsManager.settledIdentity.value;
    if (identity == null || identity != SharedPreferencesUtil().uid) return;
    final payload = await AnalyticsManager().getFeatureFlagPayload('mobile-remote-copy');
    if (AnalyticsManager.settledIdentity.value != identity) return;
    if (payload == null) {
      RemoteCopy.active = null;
      if (_cacheOwner != null) _forget();
      return;
    }
    final text = jsonEncode(payload);
    // The same payload keeps its snapshot, so an exposure is not sent again.
    if (_cacheOwner == identity && _cachedText == text && RemoteCopy.active?.owner == identity) return;
    final seen = _cacheOwner == identity && _cachedText == text;
    final copy = _install(identity, payload);
    if (seen) return;
    _cacheOwner = identity;
    _cachedText = text;
    unawaited(SharedPreferencesUtil().saveString(cacheKey, jsonEncode({'uid': identity, 'payload': text})));
    // Once per payload a phone sees: each refused part shows the built-in message instead.
    for (final reason in copy.rejections.keys) {
      recordFallback(RemoteCopyFallbackEvent(reason), emit: debugFallbackSink);
    }
  }

  static bool _recordExposure(String test, String arm) {
    final identity = AnalyticsManager.settledIdentity.value;
    if (identity == null || identity != RemoteCopy.active?.owner) return false;
    // Lookups run inside build.
    scheduleMicrotask(() => AnalyticsManager().recordFeatureFlagExposure(test, arm));
    return true;
  }
}

/// A payload part was refused and the built-in message shows in its place.
class RemoteCopyFallbackEvent extends FallbackEvent {
  const RemoteCopyFallbackEvent(this.reason);
  final RemoteCopyRejection reason;
  @override
  Map<String, String> toFields() => {
        'component': 'remote_copy',
        'area': 'remote_copy',
        'from': 'remote',
        'to': 'built_in',
        'reason': reason.wireName,
        'outcome': ApiFallbackOutcome.degraded.name,
      };
}

/// [AppLocalizations.delegate] with the remote copy consulted before each built-in message.
class RemoteCopyLocalizationsDelegate extends LocalizationsDelegate<AppLocalizations> {
  const RemoteCopyLocalizationsDelegate();

  @override
  bool isSupported(Locale locale) => AppLocalizations.delegate.isSupported(locale);

  @override
  Future<AppLocalizations> load(Locale locale) => SynchronousFuture(lookupRemoteCopyLocalizations(locale));

  @override
  bool shouldReload(RemoteCopyLocalizationsDelegate old) => false;
}
