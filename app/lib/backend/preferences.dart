// SharedPreferencesUtil: the app's persisted settings surface plus the auth
// token store bridge (tokens in flutter_secure_storage, expiry in prefs).
//
// Nearly every service reads settings from here -- capture alone reads dozens
// -- so initialization order matters, and the one-time
// migrateAuthTokenFromPrefs() must run during init so existing sessions keep
// their token after upgrade.
import 'dart:async';
import 'dart:convert';
import 'dart:io' show Platform;
import 'dart:math' show max, min;

import 'package:clock/clock.dart';
import 'package:collection/collection.dart';
import 'package:omi/services/capture/local_stt_custody.dart';
import 'package:crypto/crypto.dart' show sha256;
import 'package:flutter/foundation.dart' show ValueListenable, ValueNotifier, debugPrint, visibleForTesting;
import 'package:flutter/services.dart' show MethodChannel, PlatformException;
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences_quarantine.dart';
import 'package:omi/backend/recording_choices.dart';
import 'package:omi/backend/recording_park_preferences.dart';
import 'package:omi/backend/schema/app.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/memory.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/backend/schema/person.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/services/capture/capture_policy.dart';
import 'package:omi/services/capture/pendant_button_mapping.dart';
import 'package:omi/services/devices/connectors/device_connection.dart' show DeviceConnectionFactory;
import 'package:omi/services/devices/device_last_seen_store.dart';
import 'package:omi/services/devices/discovery/device_locator.dart' show TransportKind;
import 'package:omi/services/experiments/pendant_absence.dart';
import 'package:omi/services/wals/legacy_pause_filter.dart';
import 'package:omi/services/wals/wal_coverage_waits.dart' show WalCoverageFileStore;
import 'package:omi/utils/analytics/analytics_choice.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/off_ui_isolate.dart';
import 'package:omi/utils/conversation_cache_decode.dart';
import 'package:omi/utils/conversation_cache_encode.dart';
import 'package:omi/utils/id_token_claims.dart';
import 'package:omi/env/physical_qualification.dart';

part 'preferences_memory_deletes.dart';
part 'transcription_preference.dart';
part 'preferences_people.dart';

typedef CapturePolicyBridge = Future<Object?> Function(String method, Map<String, Object> arguments);

/// See [SharedPreferencesUtil.savedDeviceOwnership].
typedef SavedDeviceOwnership = ({String uid, String id, bool? paired, BtDevice? omi});

const originalBatchDirectoryKey = 'originalBatchAudioDir';

/// When a deleted pendant conversation was recorded, in epoch seconds. [after] is the end of the conversation
/// kept before it and [before] the start of the one kept after it.
typedef DeletedConversationTime = ({double start, double end, double after, double before});

class SharedPreferencesUtil {
  // The policy belongs to this phone's recordings, including while signed out.
  static const recordingBoundaryKey = 'recordingsAtSignOut';
  static const pendingRecordingBoundaryKey = 'pendingRecordingBoundary';
  int _retiringThrough = 0;
  int _latestRecordingTime = 0;
  bool _boundaryWriteFailed = false;
  DateTime Function()? _retirementClock;
  bool get recordingBoundaryPending => _boundaryWriteFailed || getInt(pendingRecordingBoundaryKey) != 0;

  // Observe even when cleanup is disabled. A clock adjustment before sign-out
  // must not turn a recording already here into a post-sign-out recording.
  bool observeRecordingTime(int now) {
    _latestRecordingTime = max(_latestRecordingTime, now);
    return now >= _latestRecordingTime && now >= recordingsAtSignOut;
  }

  int get recordingsAtSignOut =>
      max(_retiringThrough, max(getInt(recordingBoundaryKey), getInt(pendingRecordingBoundaryKey)));

  // Only one clear can consume a complete inventory. A context-free reset
  // cannot certify the time of recordings it never loaded.
  void retireRecordingsThrough(
    int seconds, {
    required int latestStart,
    required bool incomplete,
    required DateTime Function() clock,
  }) {
    _extendRecordingBoundary(max(seconds, latestStart));
    _retirementClock = observeRecordingTime(seconds) && !incomplete ? clock : null;
  }

  void _extendRecordingBoundary(int seconds) {
    _retiringThrough = max(recordingsAtSignOut, max(_latestRecordingTime, seconds));
  }

  Future<void> _saveRecordingBoundary(SharedPreferences prefs, DateTime Function()? clock) async {
    final now = (clock ?? DateTime.now)().millisecondsSinceEpoch ~/ 1000;
    _extendRecordingBoundary(now);
    final reliable = observeRecordingTime(now) && clock != null;
    final boundary = recordingsAtSignOut;
    _boundaryWriteFailed = true;
    // Write the intent first. A failed replacement must still be visible
    // after a restart, even with an older receipt on disk.
    Future<bool> write(String key) async {
      try {
        return await prefs.setInt(key, boundary);
      } catch (_) {
        return false; // Account data must be cleared even on storage errors.
      }
    }

    final pending = await write(pendingRecordingBoundaryKey);
    final saved = await write(recordingBoundaryKey) || await write(recordingBoundaryKey);
    if (!saved || !reliable || !observeRecordingTime(clock().millisecondsSinceEpoch ~/ 1000)) {
      // Only a subsequent sign-out with a reliable clock can resolve this.
      if (!pending && !await write(pendingRecordingBoundaryKey)) {
        debugPrint('Could not persist the pending recording boundary');
      }
      return;
    }
    try {
      _boundaryWriteFailed = !await prefs.remove(pendingRecordingBoundaryKey);
    } catch (_) {
      // The durable intent remains in force.
    }
  }

  static const phoneAudioRetentionKeys = {
    'unlimitedLocalStorageEnabled',
    'localAudioRetention',
    'autoRemoveSyncedCopies',
    'autoRemoveSyncedCopiesDays',
    'autoRemoveSyncedCopiesDefaultMigrated',
    'localAudioRetentionDefaultMigrated',
  };

  static final SharedPreferencesUtil _instance = SharedPreferencesUtil._internal();
  static SharedPreferences? _preferences;
  static SharedPreferences? get rawPreferences => _preferences;

  static Future<void> enqueueLegacyPauseUpdate(
    Future<void> Function(SharedPreferences? prefs, bool muted) update,
  ) {
    final op = _capturePolicyQueue.then((_) => update(_preferences, _capturePolicyCache.muted));
    _capturePolicyQueue = op.then<void>((_) {}, onError: (Object _, StackTrace __) {});
    return op;
  }

  static FlutterSecureStorage? _secureStorage;
  final _deviceChanges = StreamController<void>.broadcast(sync: true);
  Stream<void> get deviceChanges => _deviceChanges.stream;

  /// Something [accountBtDevice] reads was written. Apart from [deviceChanges], which makes the service reconnect.
  final _accountBtDeviceChanges = StreamController<void>.broadcast();
  Stream<void> get accountBtDeviceChanges => _accountBtDeviceChanges.stream;

  /// Moves with every announced change, so a history [savedDeviceOwnership] only finds by scanning still counts.
  int _accountBtDeviceRevision = 0;

  void _noteAccountBtDevice(String key) {
    if (key == 'uid' || key == 'btDevice' || key.startsWith('pairedDeviceIds:')) {
      _accountBtDeviceRevision++;
      _accountBtDeviceChanges.add(null);
    }
  }

  // Provider catalog snapshots are valid until persistence or account identity
  // changes. Track raw writes too, rather than only the typed appsList setter.
  static int _appsListRevision = 0;
  int get appsListRevision => _appsListRevision;

  /// In-memory cache so [authToken] stays a sync getter (call sites are sync).
  static String _authTokenCache = '';

  /// Used under `flutter test` when no [FlutterSecureStorage] is injected, so
  /// production code never calls `@visibleForTesting` mock APIs.
  static Map<String, String>? _testSecureFallback;

  static const String _authTokenSecureKey = 'authToken';
  static const String _authTokenMigratedPrefsKey = 'authTokenSecureMigrated';

  /// Plain prefs mirror for in-tree native readers (Android background socket).
  static const String _nativeAuthTokenPrefsKey = 'nativeAuthToken';

  /// Native capture implementations read this same SharedPreferences value
  /// when Dart is backgrounded or suspended.
  static const String capturePolicyKey = 'capturePolicy';
  static const String _legacyDeviceMutedKey = 'deviceMuted';
  static const String _legacyBatchMutedKey = 'batchMuted';
  static const MethodChannel _capturePolicyChannel = MethodChannel('com.omi/capture_policy');
  static CapturePolicyBridge? _capturePolicyBridgeForTesting;

  // Fail closed until initialization has loaded the persisted policy.  This
  // also makes an early read safe while the app is still bringing up prefs.
  static CapturePolicy _capturePolicyCache = const CapturePolicy(revision: 0, muted: true);
  static int _capturePolicyNextRevision = 0;
  static Future<void> _capturePolicyQueue = Future<void>.value();

  static bool _mirrorNativeAuthToken = false;

  static const int _duplicateKeychainItem = -25299;

  static const IOSOptions _anyAccessibilityIos = IOSOptions(accessibility: null);
  static const MacOsOptions _anyAccessibilityMacOs = MacOsOptions(accessibility: null);

  static Future<void> _secureQueue = Future<void>.value();
  static final Set<String> _quarantinePending = <String>{};

  factory SharedPreferencesUtil() {
    return _instance;
  }

  SharedPreferencesUtil._internal();

  /// Written only by `PlatformManager.loadDeviceIdHash`; the native uploaders read this key too.
  static const String deviceIdHashKey = 'deviceIdHash';
  static const String deviceIdHashPinnedKey = 'deviceIdHashPinned';
  String get deviceIdHash => getString(deviceIdHashKey);

  static const String appearanceModeKey = 'appearanceMode';
  static const String appearanceDefaultMigrationKey = 'appearanceDefaultMigration';

  String get appearanceMode => getString(appearanceModeKey, defaultValue: 'light');

  Future<void> setAppearanceMode(String mode) async {
    final prefs = _preferences ?? await SharedPreferences.getInstance();
    await prefs.setString(appearanceModeKey, mode);
  }

  static Future<void> init({FlutterSecureStorage? secureStorage, bool? mirrorNativeAuthToken}) async {
    _conversationCacheReadSession++;
    _cachedConversationsGeneration++;
    _confirmedConversationDeletes.clear();
    _preferences = await SharedPreferences.getInstance();
    _instance._retiringThrough = 0;
    _instance._latestRecordingTime = 0;
    _instance._boundaryWriteFailed = false;
    _instance._retirementClock = null;
    if (!PhysicalQualification.enabled) await PreferenceQuarantine.restoreThenPrune(_preferences!);
    _appsListRevision++;
    if (!PhysicalQualification.enabled) await _quarantineBootSettings();
    await AnalyticsChoice.load(_preferences!);
    await _migrateAppearanceDefault();
    await _migratePendantReconnectNudgeCap(_preferences!);
    _mirrorNativeAuthToken = mirrorNativeAuthToken ?? Platform.isAndroid;
    await _loadCapturePolicy();
    await _reconcileNativeCapturePolicy();
    await LegacyPauseWindowStore.reconcileOnStartup(_preferences, muted: _capturePolicyCache.muted);
    if (secureStorage != null) {
      _secureStorage = secureStorage;
      _testSecureFallback = null;
    } else if (Platform.environment.containsKey('FLUTTER_TEST')) {
      // Hermetic unit tests have no secure-storage plugin channel.
      _secureStorage = null;
      _testSecureFallback = <String, String>{};
    } else {
      _secureStorage = const FlutterSecureStorage(
        aOptions: AndroidOptions(encryptedSharedPreferences: true),
        iOptions: IOSOptions(accessibility: KeychainAccessibility.first_unlock),
      );
      _testSecureFallback = null;
    }
    await migrateAuthTokenFromPrefs();
    _authTokenCache = await _readSecureAuthToken() ?? '';
    // Codex P2: a failed secure write leaves the legacy prefs token; still use it.
    if (_authTokenCache.isEmpty) {
      _authTokenCache = _instance.getString('authToken');
    }
    // No token here is not a sign-out (that removes the mirror itself): Android may hold its own renewed one.
    if (_authTokenCache.isNotEmpty || !_mirrorNativeAuthToken) await _syncNativeAuthToken(_authTokenCache);
  }

  /// Pin Light for everyone who never chose an appearance by hand. The Oct 4 2026
  /// upgrade (#20355) gave existing installs System, so phones in dark mode opened a
  /// dark Omi without anyone asking for it; that migrated value is flipped to Light
  /// once. The migration marker is only ever written here, so a stored System whose
  /// marker still says System came from the migration, not from Settings. Explicit
  /// Dark, and System chosen after a Light default, are kept.
  static Future<void> _migrateAppearanceDefault() async {
    final prefs = _preferences!;
    final savedDefault = prefs.get(appearanceDefaultMigrationKey);
    if (prefs.containsKey(appearanceModeKey)) {
      if (prefs.get(appearanceModeKey) == 'system' && savedDefault == 'system') {
        await _persistAppearanceDecision(prefs, 'light', savedDefault: savedDefault);
      }
      return;
    }
    await _persistAppearanceDecision(prefs, 'light', savedDefault: savedDefault);
  }

  /// Save the decision before attempting the appearance write. Later startup
  /// stages stamp boot/version/onboarding history, which must not change this
  /// decision if the appearance write fails and the next process retries it.
  /// Attempt each write independently: either durable value is sufficient.
  /// If both fail, the cached choice still works this boot, but no decision can
  /// survive a process restart without a successful storage write.
  static Future<void> _persistAppearanceDecision(SharedPreferences prefs, String mode,
      {required Object? savedDefault}) async {
    for (final key in [if (savedDefault != mode) appearanceDefaultMigrationKey, appearanceModeKey]) {
      try {
        if (!await prefs.setString(key, mode)) {
          Logger.debug('Appearance default migration could not persist $key');
        }
      } catch (e, stack) {
        Logger.debug('Appearance default migration failed for $key: $e');
        Logger.debug('Stack: $stack');
      }
    }
  }

  /// Whether a raw stored value is a string list. Not `value is List<String>`: on iOS/macOS (and for
  /// Android lists in the legacy encoding) a list loaded from disk is `List<Object?>`, which
  /// `SharedPreferences.get` does not convert, so that test rejects every valid saved list.
  static bool _isStoredStringList(Object value) => value is List && value.every((item) => item is String);

  static Future<void> _quarantineBootSettings() async {
    final prefs = _preferences!;
    final expected = <String, bool Function(Object)>{
      'authToken': (value) => value is String,
      _authTokenMigratedPrefsKey: (value) => value is bool,
      deviceIdHashKey: (value) => value is String,
      appearanceModeKey: (value) => value is String,
      'onboardingCompleted': (value) => value is bool,
      'uid': (value) => value is String,
      'fullName': (value) => value is String,
      'batchModeEnabled': (value) => value is bool,
      'flash_page_pending_uploads': _isStoredStringList,
      'limitless_wal_migration_v1': (value) => value is bool,
    };
    for (final entry in expected.entries) {
      final value = prefs.get(entry.key);
      if (value != null && !entry.value(value)) {
        await _quarantine(entry.key, value, reason: 'invalid_schema');
      }
    }
  }

  static Future<void> _quarantine(String key, Object value, {required String reason}) async {
    final prefs = _preferences;
    if (prefs == null || !_quarantinePending.add(key)) return;
    try {
      await PreferenceQuarantine.archive(prefs, key, value, reason: reason);
    } finally {
      _quarantinePending.remove(key);
    }
  }

  /// Loads the canonical capture policy and performs the one-time migration
  /// from the two legacy booleans.  A failed migration leaves the legacy keys
  /// untouched and keeps Dart fail-closed until a later successful write.
  static Future<void> _loadCapturePolicy() async {
    _capturePolicyQueue = Future<void>.value();
    final prefs = _preferences;
    if (prefs == null) {
      _capturePolicyCache = const CapturePolicy(revision: 0, muted: true);
      _capturePolicyNextRevision = 0;
      return;
    }

    final raw = prefs.get(capturePolicyKey);
    final parsed = raw is String ? CapturePolicy.tryParse(raw) : null;
    final hasCanonical = prefs.containsKey(capturePolicyKey);
    final hasLegacy = prefs.containsKey(_legacyDeviceMutedKey) || prefs.containsKey(_legacyBatchMutedKey);

    if (!PhysicalQualification.enabled && hasCanonical && parsed == null && raw != null) {
      await _quarantine(capturePolicyKey, raw, reason: 'invalid_schema');
    }

    if (parsed != null) {
      _capturePolicyCache = parsed;
      _capturePolicyNextRevision = parsed.revision;

      // Clean up old keys only after the canonical value has been written
      // successfully. Rewriting is needed when legacy keys remain so a failed
      // platform write cannot accidentally make the migration appear complete.
      if (hasLegacy) {
        try {
          final persisted = await _persistCapturePolicy(parsed);
          if (persisted) await _removeLegacyCapturePolicy();
        } catch (e, stack) {
          Logger.debug('Capture policy cleanup failed: $e');
          Logger.debug('Stack: $stack');
        }
      }
      return;
    }

    final fallback = !hasCanonical
        ? CapturePolicy.fromLegacy(
            deviceMuted: prefs.get(_legacyDeviceMutedKey) == true,
            batchMuted: prefs.get(_legacyBatchMutedKey) == true,
          )
        : const CapturePolicy(revision: 0, muted: true);

    try {
      final persisted = await _persistCapturePolicy(fallback);
      if (persisted) {
        _capturePolicyCache = fallback;
        _capturePolicyNextRevision = fallback.revision;
        await _removeLegacyCapturePolicy();
        return;
      }
    } catch (e, stack) {
      Logger.debug('Capture policy migration failed: $e');
      Logger.debug('Stack: $stack');
    }

    // A policy that could not be made durable must not authorize capture in
    // memory. Keep legacy values for a retry on the next initialization.
    _capturePolicyCache = const CapturePolicy(revision: 0, muted: true);
    _capturePolicyNextRevision = 0;
  }

  static Future<bool> _persistCapturePolicy(CapturePolicy policy) async {
    final prefs = _preferences;
    if (prefs == null) return false;
    final persisted = await prefs.setString(capturePolicyKey, policy.encode());
    if (!persisted) {
      // SharedPreferences updates its Dart cache before asking the platform
      // store to persist. Reload the last durable value so a false result is
      // not mistaken for a successful in-memory write by a later read.
      try {
        await prefs.reload();
      } catch (e, stack) {
        Logger.debug('Capture policy reload after failed write failed: $e');
        Logger.debug('Stack: $stack');
      }
      return false;
    }
    return true;
  }

  static Future<void> _removeLegacyCapturePolicy() async {
    final prefs = _preferences;
    if (prefs == null) return;
    await prefs.remove(_legacyDeviceMutedKey);
    await prefs.remove(_legacyBatchMutedKey);
  }

  /// Native capture can outlive the Flutter engine. If it has already seen a
  /// newer policy revision, keep Dart closed until a newer explicit intent
  /// catches it up. This is the recovery path for a failed write followed by
  /// Flutter engine reconstruction in the same process.
  static Future<void> _reconcileNativeCapturePolicy() async {
    if (_capturePolicyBridgeForTesting == null && !Platform.isAndroid && !Platform.isIOS) return;

    final rawRevision = await _invokeCapturePolicyBridge('getRevision', const <String, Object>{});
    if (rawRevision is! int || rawRevision < 0) {
      throw StateError('Native capture policy returned an invalid revision');
    }
    if (rawRevision > _capturePolicyCache.revision) {
      _capturePolicyCache = CapturePolicy(revision: rawRevision, muted: true);
      _capturePolicyNextRevision = rawRevision;
      return;
    }
    // Re-acknowledge the durable intent after engine reconstruction. Native
    // treats an equal revision as idempotent for the same intent and accepts
    // the durable state when recovering a missed release acknowledgement.
    await _applyNativeCapturePolicy(_capturePolicyCache);
  }

  static Future<void> _applyNativeCapturePolicy(CapturePolicy policy) async {
    await _invokeCapturePolicyBridge('setMuted', <String, Object>{'muted': policy.muted, 'revision': policy.revision});
  }

  static Future<Object?> _invokeCapturePolicyBridge(String method, Map<String, Object> arguments) async {
    final bridge = _capturePolicyBridgeForTesting;
    if (bridge != null) return bridge(method, arguments);
    if (!Platform.isAndroid && !Platform.isIOS) return null;
    return _capturePolicyChannel.invokeMethod<Object?>(method, arguments);
  }

  @visibleForTesting
  static set capturePolicyBridgeForTesting(CapturePolicyBridge? bridge) => _capturePolicyBridgeForTesting = bridge;

  /// The effective policy currently visible to Dart.  Mute is published before
  /// its async persistence completes; unmute is published only after the
  /// corresponding write is acknowledged.
  CapturePolicy get capturePolicy => _capturePolicyCache;

  // Read-only compatibility projections for existing injected preference
  // contracts. Neither alias reads or writes a legacy preference key.
  bool get deviceMuted => capturePolicy.muted;
  bool get batchMuted => capturePolicy.muted;

  /// When this phone first knew of the pause now in force; null when there is none. The pendant keeps
  /// no time for its own pause, so one it reports counts from that report: never too early.
  DateTime? get pausedSince {
    final open = LegacyPauseWindowStore.loadWindows(_preferences).where((window) => window.end == null).lastOrNull;
    if (open == null) return null;
    return DateTime.fromMillisecondsSinceEpoch(max(open.start, _preferences?.getInt(_pauseLeftBehindKey) ?? 0) * 1000);
  }

  /// When [clear] last left a pause in force: the next account counts that pause from then.
  static const _pauseLeftBehindKey = 'pauseLeftBehindAt';

  /// Persists a new capture authorization in revision order.
  ///
  /// Writes are serialized because native readers may observe the preference
  /// outside Dart.  A failed write is surfaced to the caller and leaves the
  /// effective in-memory state muted.  If a newer request arrives while an
  /// older write is pending, the older completion cannot publish stale state.
  Future<CapturePolicy> setCaptureMuted(bool muted) {
    final requested = CapturePolicy(revision: ++_capturePolicyNextRevision, muted: muted);

    // A mute command takes effect immediately. Unmute waits for persistence so
    // a slow or failed write cannot expose an authorization that native code
    // has not received yet.
    if (muted) _capturePolicyCache = requested;
    // Observe errors immediately even if an older durable write holds the queue.
    // Defer reporting until this intent has also attempted its durable deny.
    final nativeMute = muted
        ? _applyNativeCapturePolicy(
            requested,
          ).then<(Object, StackTrace)?>((_) => null, onError: (Object error, StackTrace stack) => (error, stack))
        : Future<(Object, StackTrace)?>.value();

    final operation = _capturePolicyQueue.then((_) async {
      try {
        final nativeMuteFailure = await nativeMute;
        final persisted = await _persistCapturePolicy(requested);
        if (!persisted) {
          throw StateError('Failed to persist capture policy revision ${requested.revision}');
        }
        if (muted) await LegacyPauseWindowStore.recordPolicyTransition(_preferences, muted: true);

        if (nativeMuteFailure != null) {
          Error.throwWithStackTrace(nativeMuteFailure.$1, nativeMuteFailure.$2);
        }

        if (!muted && _capturePolicyNextRevision == requested.revision) {
          // Release native admission only after the durable policy is visible.
          // A channel error leaves the native latch closed and is propagated.
          try {
            await _applyNativeCapturePolicy(requested);
          } catch (error) {
            if (_capturePolicyNextRevision == requested.revision) {
              final rollback = CapturePolicy(revision: ++_capturePolicyNextRevision, muted: true);
              _capturePolicyCache = rollback;
              try {
                final persistedRollback = await _persistCapturePolicy(rollback);
                if (!persistedRollback) {
                  Logger.debug('Capture policy rollback did not persist');
                }
              } catch (rollbackError, rollbackStack) {
                Logger.debug('Capture policy rollback failed: $rollbackError');
                Logger.debug('Stack: $rollbackStack');
              }
            }
            rethrow;
          }
        }

        if (_capturePolicyNextRevision == requested.revision) {
          _capturePolicyCache = requested;
        }
        if (!muted) await LegacyPauseWindowStore.recordPolicyTransition(_preferences, muted: false);
        return requested;
      } catch (error) {
        // Never let a failed unmute publish an unmuted policy. Preserve a
        // newer request if one has already superseded this operation.
        if (_capturePolicyNextRevision == requested.revision) {
          _capturePolicyCache = CapturePolicy(revision: requested.revision, muted: true);
        }
        rethrow;
      }
    });

    // Keep the queue usable after a failed operation while preserving the
    // original error for this caller.
    _capturePolicyQueue = operation.then<void>((_) {}, onError: (Object _, StackTrace __) {});
    return operation;
  }

  /// One-time move of `authToken` from SharedPreferences into secure storage.
  ///
  /// Called from [init] at startup. Idempotent: a prefs flag skips work after
  /// the first successful pass. If secure storage already has a token, the
  /// prefs copy is discarded so we never overwrite a newer secure value.
  static Future<void> migrateAuthTokenFromPrefs() async {
    final prefs = _preferences;
    if (prefs == null || (_secureStorage == null && _testSecureFallback == null)) return;
    if (prefs.get(_authTokenMigratedPrefsKey) == true) {
      // Scrub any prefs residue written after migration (e.g. stale native/cache paths).
      if (prefs.containsKey('authToken')) {
        await prefs.remove('authToken');
      }
      return;
    }

    final rawToken = prefs.get('authToken');
    final legacyToken = rawToken is String ? rawToken : null;
    try {
      final existingSecure = await _readSecureAuthToken();
      if ((existingSecure == null || existingSecure.isEmpty) && legacyToken != null && legacyToken.isNotEmpty) {
        final persisted = await _writeSecureAuthToken(legacyToken);
        if (!persisted) return;
      }
      if (legacyToken != null) {
        await prefs.remove('authToken');
      }
      await prefs.setBool(_authTokenMigratedPrefsKey, true);
    } catch (e, stack) {
      // Leave the prefs copy and migration flag unset so the next launch retries.
      Logger.debug('authToken secure migration failed: $e');
      Logger.debug('Stack: $stack');
    }
  }

  static Future<T?> _runSecure<T extends Object>(String op, Future<T?> Function() action) {
    final result = Completer<T?>();
    _secureQueue = _secureQueue.then((_) async {
      try {
        result.complete(await action());
      } catch (e, stack) {
        Logger.debug('Secure storage $op failed: $e');
        Logger.debug('Stack: $stack');
        result.complete(null);
      }
    });
    return result.future;
  }

  static bool _isDuplicateKeychainItem(PlatformException e) =>
      e.details == _duplicateKeychainItem || (e.message?.contains('$_duplicateKeychainItem') ?? false);

  static Future<String?> _readSecureAuthToken() async {
    final fallback = _testSecureFallback;
    if (fallback != null) return fallback[_authTokenSecureKey];
    final storage = _secureStorage;
    if (storage == null) return null;
    return _runSecure<String>('read', () => storage.read(key: _authTokenSecureKey));
  }

  static Future<bool> _writeSecureAuthToken(String value) async {
    final fallback = _testSecureFallback;
    if (fallback != null) {
      fallback[_authTokenSecureKey] = value;
      return true;
    }
    final storage = _secureStorage;
    if (storage == null) return false;
    final wrote = await _runSecure<bool>('write', () async {
      try {
        await storage.write(key: _authTokenSecureKey, value: value);
      } on PlatformException catch (e) {
        if (!_isDuplicateKeychainItem(e)) rethrow;
        await storage.delete(
          key: _authTokenSecureKey,
          iOptions: _anyAccessibilityIos,
          mOptions: _anyAccessibilityMacOs,
        );
        await storage.write(key: _authTokenSecureKey, value: value);
      }
      return true;
    });
    return wrote ?? false;
  }

  static Future<void> _deleteSecureAuthToken({bool keepNativeMirror = false}) async {
    final fallback = _testSecureFallback;
    if (fallback != null) {
      fallback.remove(_authTokenSecureKey);
    } else {
      final storage = _secureStorage;
      if (storage != null) {
        await _runSecure<bool>('delete', () async {
          await storage.delete(
            key: _authTokenSecureKey,
            iOptions: _anyAccessibilityIos,
            mOptions: _anyAccessibilityMacOs,
          );
          return true;
        });
      }
    }
    if (!keepNativeMirror) await _syncNativeAuthToken('');
  }

  /// Native Android still reads SharedPreferences. Mirror the live token there
  /// under a dedicated key so background streaming survives the secure migration.
  static Future<void> _syncNativeAuthToken(String value) async {
    final prefs = _preferences;
    if (prefs == null) return;
    if (value.isEmpty || !_mirrorNativeAuthToken) {
      await prefs.remove(_nativeAuthTokenPrefsKey);
    } else {
      // Android renews the mirror natively while Flutter is gone, so a starting
      // engine can hold an older token than the one already stored.
      if (idTokenOutlives(prefs.getString(_nativeAuthTokenPrefsKey) ?? '', value)) return;
      await prefs.setString(_nativeAuthTokenPrefsKey, value);
    }
  }

  /// Picks up values written natively (the Dart cache doesn't see those otherwise).
  static Future<void> reload() async {
    await _preferences?.reload();
  }

  int get pendantPagesStored => getInt('pendantPagesStored');

  bool get pendantDraining => getBool('pendantDraining');

  bool get pendantStorageAlmostFull => getBool('pendantStorageAlmostFull');

  set uid(String value) => saveString('uid', value);

  String get uid => getString('uid');

  //-------------------------------- Device ----------------------------------//

  set btDevice(BtDevice value) {
    saveString('btDevice', jsonEncode(value.toJson()));
    if (value.id.isNotEmpty) {
      final devices = _upsertBtDevice(value);
      saveStringList('btDevices', devices.map((device) => jsonEncode(device.toJson())).toList());
    }
  }

  Future<void> btDeviceSet(BtDevice value) async {
    await saveString('btDevice', jsonEncode(value.toJson()));
    await btDeviceAdd(value);
  }

  BtDevice get btDevice {
    final String device = getString('btDevice');
    if (device.isEmpty) return BtDevice(id: '', name: '', type: DeviceType.omi, rssi: 0);
    try {
      final decoded = jsonDecode(device);
      if (decoded is Map<String, dynamic>) {
        final parsed = BtDevice.fromJson(decoded);
        if (parsed.id.isNotEmpty) return parsed;
      }
      Logger.debug(
        PhysicalQualification.enabled
            ? 'Stored device is not a JSON object: ${decoded.runtimeType}'
            : 'Stored device is not a JSON object',
      );
    } catch (e) {
      Logger.debug(PhysicalQualification.enabled ? 'Error decoding stored device: $e' : 'Error decoding stored device');
    }
    if (!PhysicalQualification.enabled) unawaited(_quarantine('btDevice', device, reason: 'invalid_schema'));
    return BtDevice(id: '', name: '', type: DeviceType.omi, rssi: 0);
  }

  /// The saved Omi that Connect can reach, with the signed-in account that owns it, else null. [btDevice]
  /// is the phone's and outlives Sign Out, so the account must have connected it here, and the service
  /// reconnects only over a Bluetooth locator.
  ({String owner, BtDevice device})? get accountBtDevice {
    final saved = savedDeviceOwnership;
    final omi = saved?.omi;
    return saved == null || omi == null || saved.paired != true ? null : (owner: saved.uid, device: omi);
  }

  /// [btDevice] as the signed-in account sees it: empty when nobody is signed in or only another account is known to
  /// have connected it. A pairing nobody's name is on (an older install) still counts as this account's. Anything
  /// that speaks to a person about their Omi reads this or [accountSavedDevices], never the phone's own values.
  BtDevice get accountSavedDevice {
    final ownership = savedDeviceOwnership;
    return ownership == null || ownership.paired == false ? BtDevice.empty() : btDevice;
  }

  /// [btDevices], by the same rule.
  List<BtDevice> get accountSavedDevices {
    final owner = uid;
    if (owner.isEmpty) return const [];
    return btDevices.where((device) => _everPaired(device.id, owner) != false).toList();
  }

  /// The saved device's id as the signed-in account sees it. `paired`: whether that account ever connected it here;
  /// false when only others are known to have, null when nobody is. `omi`: the device, when it is one Connect can
  /// reach. Null when nobody is signed in or nothing usable is saved.
  ///
  /// Home asks on every redraw and provider update, so the stored values are compared, not read again: a write or a
  /// reload replaces them. It reads the store as it is, as the typed getters quarantine (write) what they reject.
  SavedDeviceOwnership? get savedDeviceOwnership {
    final uid = _preferences?.get('uid');
    final device = _preferences?.get('btDevice');
    if (uid is! String || uid.isEmpty || device is! String || device.isEmpty) return null;
    final inputs = [
      _accountBtDeviceRevision,
      uid,
      device,
      _preferences?.get('$_pairedHistoryPrefix$uid'),
      _preferences?.get(pairedDeviceReceiptsKey),
    ];
    var same = _ownershipInputs.length == inputs.length;
    for (var i = 0; same && i < inputs.length; i++) {
      same = identical(_ownershipInputs[i], inputs[i]);
    }
    if (!same) {
      _ownershipInputs = inputs;
      _ownership = _readSavedDeviceOwnership(uid, device);
    }
    return _ownership;
  }

  List<Object?> _ownershipInputs = const [];
  SavedDeviceOwnership? _ownership;

  SavedDeviceOwnership? _readSavedDeviceOwnership(String uid, String stored) {
    final Map<String, dynamic> json;
    final String id;
    try {
      // omi-perf-allow: history-json-on-ui -- one saved device record, decoded once per change, never history
      json = jsonDecode(stored) as Map<String, dynamic>;
      id = json['id'] as String;
    } catch (_) {
      return null;
    }
    if (id.trim().isEmpty) return null;
    return (uid: uid, id: id, paired: _everPaired(id, uid), omi: _reachableOmi(json));
  }

  static BtDevice? _reachableOmi(Map<String, dynamic> json) {
    // An unknown type decodes as an Omi, so the stored one is checked: its name, or its old index.
    if (json['type'] != 'omi' && json['type'] != 0) return null;
    try {
      final BtDevice device = BtDevice.fromJson(json);
      final locator = device.locator;
      final reachable = DeviceConnectionFactory.resolveDeviceType(device) == DeviceType.omi &&
          locator?.kind == TransportKind.bluetooth &&
          locator?.bluetoothId == device.id;
      return reachable ? device : null;
    } catch (_) {
      return null;
    }
  }

  static const _pairedHistoryPrefix = 'pairedDeviceIds:';

  /// Who connected a device here, kept through Sign Out, which clears the history itself. Digests only.
  static const pairedDeviceReceiptsKey = 'paired_device_receipts';

  /// Pause and Resume requests a pendant has not answered. Names accounts only by digest.
  static const pendantMuteRequestsKey = 'pendantMuteRequests';

  Iterable<String> _pairedHistory(String uid) =>
      _storedStrings('$_pairedHistoryPrefix$uid').map((e) => e.toUpperCase());

  List<String> _storedStrings(String key) {
    final value = _preferences?.get(key);
    return value is List && _isStoredStringList(value) ? List<String>.from(value) : const [];
  }

  static String _digest(String text) => sha256.convert(utf8.encode('paired-device:$text')).toString();
  static String _pairedReceipt(String id, String uid) =>
      '${_digest(id.toUpperCase())}:${_digest('${id.toUpperCase()}:$uid')}';

  // Legacy logouts clear the login uid, but may leave paired-device receipts
  // and account-scoped keys. An unrecognised receipt is not safe to ignore.
  bool recordingHistoryMatches(String owner, Set<String> devices) {
    final prefs = _preferences;
    if (prefs == null || owner.isEmpty || owner == 'legacy' || uid != owner) return false;
    for (final key in [ownerStampPendingKey, _cachedConversationsOwnerKey, 'unfinishedAccountDeletionUid']) {
      if (prefs.containsKey(key) && prefs.getString(key) != owner) return false;
    }
    final absence = sha256.convert(utf8.encode('pendant-absence:$owner')).toString();
    final questions = prefs.getStringList('pendant_stop_question_receipts');
    if (questions != null && (questions.isEmpty || questions.any((id) => id != absence))) return false;
    for (final key in prefs.getKeys()) {
      for (final prefix in const ['pendant_last_connected_at:', 'pendant_absence_started_at:']) {
        if (key.startsWith(prefix) && key.substring(prefix.length) != absence) return false;
      }
      for (final prefix in const [
        _pairedHistoryPrefix,
        'pendant_reconnect_nudge_last_enrolled_at:',
        'readChatRepliesAloud:',
        'pendingConversationCacheEvictions:',
        'deletedConversationTimes:',
        'pendingMemories:',
        'cachedMemories:',
        'yourDaysCache:',
        'goals_tracker_local_goals:',
        'pendingPrimaryLanguage:',
        'homeSampleConversationRetired:'
      ]) {
        if (key.startsWith(prefix) && key.substring(prefix.length) != owner) return false;
      }
    }
    for (final key in ['deletedAccountUids', 'pendingDeletionOwnerUids']) {
      final ids = prefs.getStringList(key);
      if (ids != null && (ids.isEmpty || ids.any((id) => id != owner))) return false;
    }
    final paired = prefs.getStringList('$_pairedHistoryPrefix$owner');
    if (paired != null && (paired.isEmpty || paired.any((id) => id.trim().isEmpty))) return false;
    final receipts = prefs.getStringList(pairedDeviceReceiptsKey);
    if (receipts == null) return true;
    final known = {...?paired, ...devices};
    final expected = {for (final id in known) _pairedReceipt(id, owner)};
    return receipts.isNotEmpty && receipts.every(expected.contains);
  }

  bool? _everPaired(String id, String uid) {
    final key = id.toUpperCase();
    if (_pairedHistory(uid).contains(key)) return true;
    final receipts = _storedStrings(pairedDeviceReceiptsKey);
    if (receipts.isNotEmpty) {
      if (receipts.contains(_pairedReceipt(id, uid))) return true;
      final device = _digest(key);
      if (receipts.any((receipt) => receipt.startsWith(device))) return false;
    }
    return _pairedHistoryUids.any((other) => _pairedHistory(other).contains(key)) ? false : null;
  }

  Iterable<String> get _pairedHistoryUids => (_preferences?.getKeys() ?? const <String>{})
      .where((key) => key.startsWith(_pairedHistoryPrefix))
      .map((key) => key.substring(_pairedHistoryPrefix.length));

  /// Before Sign Out clears every pairing history: what [savedDeviceOwnership] still needs from them. Only a
  /// convenience for a returning owner, so a failed write is logged and never stops the sign-out.
  Future<void> keepPairedDeviceReceipts() async {
    try {
      final kept = _storedStrings(pairedDeviceReceiptsKey);
      final all = {
        ...kept,
        for (final uid in _pairedHistoryUids)
          for (final id in _pairedHistory(uid)) _pairedReceipt(id, uid),
      };
      if (all.length == kept.length) return;
      var saved = false;
      try {
        saved = await saveStringList(pairedDeviceReceiptsKey, all.toList());
      } finally {
        // The plugin shows a value before it is stored, so take back one that was refused.
        if (!saved) await _preferences?.reload();
      }
      if (!saved) Logger.debug('Could not keep the pairing receipts');
    } catch (error) {
      Logger.debug('Could not keep the pairing receipts: ${error.runtimeType}');
    }
  }

  List<BtDevice> get btDevices {
    final devices = <BtDevice>[];
    var invalid = false;
    for (final encodedDevice in getStringList('btDevices')) {
      try {
        final decoded = jsonDecode(encodedDevice);
        if (decoded is Map<String, dynamic>) {
          final device = BtDevice.fromJson(decoded);
          if (device.id.isNotEmpty && !devices.any((savedDevice) => savedDevice.id == device.id)) {
            devices.add(device);
          } else if (device.id.isEmpty) {
            invalid = true;
          }
        } else {
          invalid = true;
        }
      } catch (e) {
        Logger.debug(PhysicalQualification.enabled ? 'Error decoding saved device: $e' : 'Error decoding saved device');
        invalid = true;
      }
    }
    if (invalid && !PhysicalQualification.enabled) {
      unawaited(_quarantine('btDevices', getStringList('btDevices'), reason: 'invalid_schema'));
      devices.clear();
    }

    final legacyDevice = btDevice;
    if (devices.isEmpty && legacyDevice.id.isNotEmpty) {
      devices.add(legacyDevice);
    }
    return devices;
  }

  Future<void> btDeviceAdd(BtDevice value) async {
    if (value.id.isEmpty) return;
    final devices = _upsertBtDevice(value);
    await _saveBtDevices(devices);
    await saveString('btDevice', jsonEncode(value.toJson()));
  }

  /// Forgets a device: drops [id] from the saved list and clears the active device when it is [id].
  /// The active entry is removed, not overwritten with an empty device, which the getter would
  /// reject as corrupt and quarantine.
  Future<void> btDeviceForget(String id) async {
    if (id.isEmpty) return;
    bool matches(BtDevice device) => device.id.toUpperCase() == id.toUpperCase();
    // Read the list first: an install from before the list existed has only the active entry.
    if (uid.isNotEmpty) unawaited(remove(_offlineKey(id)));
    final remaining = btDevices.where((device) => !matches(device)).toList();
    if (matches(btDevice)) {
      final removal = _preferences?.remove('btDevice');
      _deviceChanges.add(null);
      _noteAccountBtDevice('btDevice');
      await removal;
    }
    await _saveBtDevices(remaining);
    // After the device left the saved list, so a disconnect landing meanwhile cannot write it again.
    await DeviceLastSeenStore.forget(id);
  }

  Future<void> _saveBtDevices(List<BtDevice> devices) =>
      saveStringList('btDevices', devices.map((device) => jsonEncode(device.toJson())).toList());

  List<BtDevice> _upsertBtDevice(BtDevice value) {
    final devices = btDevices;
    final index = devices.indexWhere((device) => device.id == value.id);
    if (index >= 0) {
      devices[index] = value;
    } else {
      devices.add(value);
    }
    return devices;
  }

  set deviceName(String value) => saveString('deviceName', value);

  String get customBackendUrl => getString('customBackendUrl');

  set customBackendUrl(String value) => saveString('customBackendUrl', value);

  String get deviceName => getString('deviceName');

  bool get deviceIsV2 => getBool('deviceIsV2');

  set deviceIsV2(bool value) => saveBool('deviceIsV2', value);

  bool get deviceOnboardingCompleted => getBool('deviceOnboardingCompleted');

  /// Set when the `pocket` onboarding ends without a subscription: the trial paywall opens once
  /// more on the first tap in Home, then this clears.
  bool get homeTrialSheetPending => getBool('homeTrialSheetPending');

  set homeTrialSheetPending(bool value) => saveBool('homeTrialSheetPending', value);

  set deviceOnboardingCompleted(bool value) => saveBool('deviceOnboardingCompleted', value);

  bool get omiButtonActionsEnabled => getBool('omiButtonActionsEnabled', defaultValue: true);

  set omiButtonActionsEnabled(bool value) => saveBool('omiButtonActionsEnabled', value);

  bool get backgroundModeEnabled => getBool('backgroundModeEnabled');

  set backgroundModeEnabled(bool value) => saveBool('backgroundModeEnabled', value);

  // Retired Transcribe Later (batch) mode; read natively. Always off after [retireTranscribeLater].
  bool get batchModeEnabled => getBool('batchModeEnabled');

  set batchModeEnabled(bool value) => saveBool('batchModeEnabled', value);

  // Transcribe Later: one-shot flag — when set, the native writer finalizes the
  // current file and starts a fresh one (manual "New recording" cut), then clears it.
  bool get batchCutRequested => getBool('batchCutRequested');

  set batchCutRequested(bool value) => saveBool('batchCutRequested', value);

  // Set while interactive device onboarding has temporarily suspended Transcribe Later so the
  // realtime demo works. Persisted so an app-kill mid-onboarding is self-healed on next capture start.
  bool get batchModeSuspendedForOnboarding => getBool('batchModeSuspendedForOnboarding');

  set batchModeSuspendedForOnboarding(bool value) => saveBool('batchModeSuspendedForOnboarding', value);

  /// Transcribe Later is retired (SCA-4440): turns the opt-in off once, before capture starts. What it
  /// kept stays held by its file marker (`BatchRecordingInfo.holdForUser`). Returns whether it was on.
  bool retireTranscribeLater() {
    final wasOn = batchModeEnabled || batchModeSuspendedForOnboarding;
    if (batchModeEnabled) batchModeEnabled = false;
    if (batchModeSuspendedForOnboarding) batchModeSuspendedForOnboarding = false;
    return wasOn;
  }

  int get doubleTapAction => getInt(PendantButtonMapping.doubleTapKey);
  set doubleTapAction(int value) => unawaited(saveDoubleTapAction(value));
  Future<bool> saveDoubleTapAction(int value) =>
      savePendantButtonMapping(PendantButtonMapping.fromDoubleTapPreset(value));

  // Keep backward compatibility
  bool get doubleTapPausesMuting => doubleTapAction == 1;

  set doubleTapPausesMuting(bool value) => doubleTapAction = value ? 1 : 0;

  static Future<void> Function()? beforeSttRouteChange;
  late final _transcription = _TranscriptionPreference(this);
  CustomSttConfig get customSttConfig => _transcription.current;
  bool get sttWritePending => sttWriting.value;
  ValueListenable<bool> get sttWriting => _transcription.writing;
  int get sttRevision => _transcription.revision;
  Future<bool> saveCustomSttConfig(CustomSttConfig value) => _transcription.save(value);
  bool get useCustomStt => customSttConfig.isEnabled;

  /// The user chose on-device transcription (not another custom provider). Pendant audio
  /// stored while offline then drains to the phone as phone-only custody and is transcribed
  /// there; other custom providers keep today's behaviour (no automatic drain or upload).
  bool get onDeviceSttSelected => useCustomStt && customSttConfig.provider == SttProvider.onDeviceWhisper;

  /// sttConfigId of the on-device config the paywall's "switch to free" saved, or ''.
  /// Lets a later paid plan release exactly that pin and never a user's own Custom STT.
  String get paywallOnDeviceSttConfigId => getString('paywallOnDeviceSttConfigId');

  set paywallOnDeviceSttConfigId(String value) => saveString('paywallOnDeviceSttConfigId', value);

  /// Android "On Wi-Fi later" for the phone's Whisper model: '' none, 'pin' a free plan's phone
  /// choice to persist pinned once the model lands, 'plain' a paid reader's own choice.
  String get phoneModelOnWifiPending => getString('phoneModelOnWifiPending');

  set phoneModelOnWifiPending(String value) => saveString('phoneModelOnWifiPending', value);

  // Whether offline recordings auto-sync to Omi when the device connects.
  // Defaults to true (auto-sync on) — the feature is opt-out from introduction.
  bool get autoSyncOfflineRecordings => getBool('autoSyncOfflineRecordings', defaultValue: true);

  set autoSyncOfflineRecordings(bool value) => saveBool('autoSyncOfflineRecordings', value);

  // Whether the sync health watchdog may raise stall alerts (#15501).
  // Defaults to true (kill switch): silent multi-day loss is the failure it exists for.
  bool get syncAlertsEnabled => getBool('syncAlertsEnabled', defaultValue: true);

  set syncAlertsEnabled(bool value) => saveBool('syncAlertsEnabled', value);

  // Milliseconds epoch of the last observed sync activity (BLE audio, batch
  // finalized, WAL accepted, pendant connect). 0 = never seen; the watchdog
  // seeds it on first evaluation.
  int get lastSyncTimestamp => getInt('lastSyncTimestamp', defaultValue: 0);

  set lastSyncTimestamp(int value) => saveInt('lastSyncTimestamp', value);

  // Milliseconds epoch of the last dispatched sync stall alert, for the daily cooldown.
  int get lastSyncAlertTimestamp => getInt('lastSyncAlertTimestamp', defaultValue: 0);

  set lastSyncAlertTimestamp(int value) => saveInt('lastSyncAlertTimestamp', value);

  // An open link has no offline interval. After a process death with a live
  // link, start counting at the first observed absence, never at link start.
  String _offlineKey(String id) => 'pendant_offline_since:${_pairedReceipt(id, uid)}';

  int get pendantOfflineSince {
    final saved = savedDeviceOwnership;
    if (saved == null || saved.paired != true) return 0;
    return getInt(_offlineKey(saved.id));
  }

  void recordPendantLink(BtDevice device, {DateTime? disconnectedAt}) {
    if (uid.isEmpty || !PendantAbsence.isPendant(device)) return;
    final key = _offlineKey(device.id);
    if (disconnectedAt == null) {
      if (getInt(key) != 0) unawaited(remove(key));
    } else if (getInt(key) == 0) {
      unawaited(saveInt(key, disconnectedAt.millisecondsSinceEpoch));
    }
  }

  static const _pendantReconnectNudgeLastShownKey = 'pendant_reconnect_nudge_last_shown_at';

  int get pendantReconnectNudgeLastShownAt => getInt(_pendantReconnectNudgeLastShownKey);

  set pendantReconnectNudgeLastShownAt(int value) => unawaited(saveInt(_pendantReconnectNudgeLastShownKey, value));

  static Future<void> _migratePendantReconnectNudgeCap(SharedPreferences prefs) async {
    if (prefs.containsKey(_pendantReconnectNudgeLastShownKey)) return;
    var latest = 0;
    for (final key in prefs.getKeys().where((key) => key.startsWith('$_pendantReconnectNudgeLastShownKey:'))) {
      final value = prefs.get(key);
      if (value is int && value > latest) latest = value;
    }
    if (latest > 0) await prefs.setInt(_pendantReconnectNudgeLastShownKey, latest);
  }

  int get pendantReconnectNudgeLastEnrolledAt =>
      uid.isEmpty ? 0 : getInt(_userScopedKey('pendant_reconnect_nudge_last_enrolled_at', uid));

  set pendantReconnectNudgeLastEnrolledAt(int value) {
    if (uid.isNotEmpty) unawaited(saveInt(_userScopedKey('pendant_reconnect_nudge_last_enrolled_at', uid), value));
  }

  // Shared with SCA-4815's drop-off question. Both surfaces check and claim
  // this same local calendar day (yyyy-MM-dd) when showing, in one sync turn.
  static const _pendantDropoffSurfaceLastDayKey = 'pendant_dropoff_surface_last_day';

  String get pendantDropoffSurfaceLastDay => getString(_pendantDropoffSurfaceLastDayKey);

  set pendantDropoffSurfaceLastDay(String value) => unawaited(saveString(_pendantDropoffSurfaceLastDayKey, value));

  // Per-provider config storage
  CustomSttConfig? getConfigForProvider(SttProvider provider) {
    final json = getString('sttConfig_${provider.name}');
    if (json.isEmpty) return null;
    try {
      return CustomSttConfig.fromJson(jsonDecode(json));
    } catch (e) {
      Logger.debug('Error loading config for ${provider.name}: $e');
      return null;
    }
  }

  Future<bool> saveConfigForProvider(SttProvider provider, CustomSttConfig config) {
    return saveString('sttConfig_${provider.name}', jsonEncode(config.toJson()));
  }

  //----------------------------- Permissions ---------------------------------//

  set notificationsEnabled(bool value) => saveBool('notificationsEnabled', value);

  bool get notificationsEnabled => getBool('notificationsEnabled');

  set locationEnabled(bool value) => saveBool('locationEnabled', value);

  bool get locationEnabled => getBool('locationEnabled');

  //---------------------- Developer Settings ---------------------------------//

  String get webhookOnConversationCreated => getString('webhookOnConversationCreated');

  set webhookOnConversationCreated(String value) => saveString('webhookOnConversationCreated', value);

  String get webhookOnTranscriptReceived => getString('webhookOnTranscriptReceived');

  set webhookOnTranscriptReceived(String value) => saveString('webhookOnTranscriptReceived', value);

  String get webhookAudioBytes => getString('webhookAudioBytes');

  set webhookAudioBytes(String value) => saveString('webhookAudioBytes', value);

  String get webhookAudioBytesDelay => getString('webhookAudioBytesDelay');

  set webhookDaySummary(String value) => saveString('webhookDaySummary', value);

  String get webhookDaySummary => getString('webhookDaySummary');

  set webhookAudioBytesDelay(String value) => saveString('webhookAudioBytesDelay', value);

  set transcriptionDiagnosticEnabled(bool value) => saveBool('transcriptionDiagnosticEnabled', value);

  bool get transcriptionDiagnosticEnabled => getBool('transcriptionDiagnosticEnabled');

  // Voice response playback mode for hardware-button replies.
  //   0 = off (never speak)
  //   1 = headphones only — AirPods / wired / USB / AirPlay (default)
  //   2 = always, including the phone speaker
  // Default is 1 so Omi never blasts a private answer out of the speaker
  // in public unless the user explicitly opts in.
  set voiceResponseMode(int value) => saveInt('voiceResponseMode', value);

  int get voiceResponseMode => getInt('voiceResponseMode', defaultValue: 1);

  set readChatRepliesAloud(bool value) {
    final ownerUid = uid;
    if (ownerUid.isEmpty) return;
    saveBool(_userScopedKey('readChatRepliesAloud', ownerUid), value);
  }

  bool get readChatRepliesAloud {
    final ownerUid = uid;
    if (ownerUid.isEmpty) return false;
    return getBool(_userScopedKey('readChatRepliesAloud', ownerUid));
  }

  // VAD Gate — server-side voice activity gating to save Deepgram costs (experimental)
  set vadGateEnabled(bool value) => saveBool('vadGateEnabled', value);

  bool get vadGateEnabled => getBool('vadGateEnabled');

  // Notification frequency (0-5): 0 = off, 5 = most frequent. Default is 0 (disabled)
  set notificationFrequency(int value) => saveInt('notificationFrequency', value);

  int get notificationFrequency => getInt('notificationFrequency', defaultValue: 0);

  bool get showCaptureLiveActivity => getBool('showCaptureLiveActivity', defaultValue: true);
  Future<bool> setShowCaptureLiveActivity(bool value) => saveBool('showCaptureLiveActivity', value);

  // Task category order for drag-and-drop sorting persistence
  // Format: { "today": ["id1", "id2"], "tomorrow": ["id3"] }
  set taskCategoryOrder(Map<String, List<String>> value) {
    final encoded = jsonEncode(value);
    saveString('taskCategoryOrder', encoded);
  }

  Map<String, List<String>> get taskCategoryOrder {
    final encoded = getString('taskCategoryOrder');
    if (encoded.isEmpty) return {};
    try {
      final decoded = jsonDecode(encoded) as Map<String, dynamic>;
      return decoded.map((key, value) => MapEntry(key, (value as List).cast<String>()));
    } catch (e) {
      return {};
    }
  }

  // Task -> goal mapping (local UI state)
  // Format: { "taskId": "goalId" }
  set taskGoalLinks(Map<String, String> value) {
    final encoded = jsonEncode(value);
    saveString('taskGoalLinks', encoded);
  }

  Map<String, String> get taskGoalLinks {
    final encoded = getString('taskGoalLinks');
    if (encoded.isEmpty) return {};
    try {
      final decoded = jsonDecode(encoded) as Map<String, dynamic>;
      return decoded.map((key, value) => MapEntry(key, value.toString()));
    } catch (e) {
      return {};
    }
  }

  // Wrapped 2025 - track if user has viewed their wrapped
  set hasViewedWrapped2025(bool value) => saveBool('hasViewedWrapped2025', value);

  bool get hasViewedWrapped2025 => getBool('hasViewedWrapped2025', defaultValue: false);

  set conversationEventsToggled(bool value) => saveBool('conversationEventsToggled', value);

  bool get conversationEventsToggled => getBool('conversationEventsToggled');

  set transcriptsToggled(bool value) => saveBool('transcriptsToggled', value);

  bool get transcriptsToggled => getBool('transcriptsToggled');

  set audioBytesToggled(bool value) => saveBool('audioBytesToggled', value);

  bool get audioBytesToggled => getBool('audioBytesToggled');

  set daySummaryToggled(bool value) => saveBool('daySummaryToggled', value);

  bool get daySummaryToggled => getBool('daySummaryToggled');

  bool get showInstallAppConfirmation => getBool('showInstallAppConfirmation', defaultValue: true);

  set showInstallAppConfirmation(bool value) => saveBool('showInstallAppConfirmation', value);

  bool get showFirmwareUpdateDialog => getBool('v2/showFirmwareUpdateDialog', defaultValue: true);

  set showFirmwareUpdateDialog(bool value) => saveBool('v2/showFirmwareUpdateDialog', value);

  String get otaWifiSsid => getString('otaWifiSsid', defaultValue: '');
  set otaWifiSsid(String value) => saveString('otaWifiSsid', value);

  String get otaWifiPassword => getString('otaWifiPassword', defaultValue: '');
  set otaWifiPassword(String value) => saveString('otaWifiPassword', value);

  int get conversationSilenceDuration => getInt('conversationSilenceDuration', defaultValue: 120);

  set conversationSilenceDuration(int value) => saveInt('conversationSilenceDuration', value);

  String get transcriptionModel => getString('transcriptionModel3', defaultValue: 'soniox');
  set transcriptionModel(String value) => saveString('transcriptionModel3', value);

  String get ratingAskAnswer => getString('ratingAskAnswer'); // '' until "Are you enjoying Omi?" is answered
  set ratingAskAnswer(String value) => saveString('ratingAskAnswer', value); // 'yes' | 'no'

  bool get onboardingCompleted => getBool('onboardingCompleted');
  set onboardingCompleted(bool value) => saveBool('onboardingCompleted', value);

  bool get aiConsentGiven => getBool('aiConsentGiven');

  set aiConsentGiven(bool value) => saveBool('aiConsentGiven', value);

  String gptCompletionCache(String key) => getString('gptCompletionCache:$key');

  setGptCompletionCache(String key, String value) => saveString('gptCompletionCache:$key', value);

  bool get optInEmotionalFeedback => getBool('optInEmotionalFeedback');

  set optInEmotionalFeedback(bool value) => saveBool('optInEmotionalFeedback', value);

  bool get devModeEnabled => getBool('devModeEnabled');

  set devModeEnabled(bool value) => saveBool('devModeEnabled', value);

  // Auto-recording feature (macOS only)
  bool get autoRecordingEnabled => getBool('autoRecordingEnabled', defaultValue: true);

  set autoRecordingEnabled(bool value) => saveBool('autoRecordingEnabled', value);

  // Developer Diagnostics
  bool get devLogsToFileEnabled => getBool('devLogsToFileEnabled');

  set devLogsToFileEnabled(bool value) => saveBool('devLogsToFileEnabled', value);

  bool get permissionStoreRecordingsEnabled => getBool('permissionStoreRecordingsEnabled');

  set permissionStoreRecordingsEnabled(bool value) => saveBool('permissionStoreRecordingsEnabled', value);

  bool get unlimitedLocalStorageEnabled => getBool('unlimitedLocalStorageEnabled');

  /// Auto-remove synced phone-local recording copies after [autoRemoveSyncedCopiesDays].
  /// Default ON for new users (no stored value): cloud storage keeps the data, the
  /// local file is only a safety copy. Existing installs are pinned OFF once by
  /// [migrateAutoRemoveSyncedCopiesDefault] so upgrading users keep today's
  /// keep-everything behaviour until they opt in.
  bool get autoRemoveSyncedCopies => getBool('autoRemoveSyncedCopies', defaultValue: true);

  set autoRemoveSyncedCopies(bool value) => saveBool('autoRemoveSyncedCopies', value);

  /// One-time split of the auto-remove default, decided on the FIRST launch
  /// that runs this build. `onboardingCompleted == true` can only mean "an
  /// existing install upgraded" on that first launch — on any later launch it
  /// equally describes a fresh install that onboarded since, which must keep
  /// the getter's ON default. So:
  /// - already onboarded → existing user: pin OFF once (key first, marker
  ///   second, so a crash mid-migration re-runs instead of half-applying);
  /// - not yet onboarded → mark the install immediately so later launches
  ///   never mistake it for an upgrade; the ON default governs it until the
  ///   user toggles.
  Future<void> migrateAutoRemoveSyncedCopiesDefault() async {
    const markerKey = 'autoRemoveSyncedCopiesDefaultMigrated';
    final prefs = _preferences;
    // Cleared onboarding on this phone is not a new install. Preserve even an absent choice.
    if (prefs == null || recordingBoundaryPending || prefs.containsKey(recordingBoundaryKey)) return;
    if (prefs.getBool(markerKey) ?? false) return;
    if (!(prefs.getBool('onboardingCompleted') ?? false)) {
      await prefs.setBool(markerKey, true);
      return;
    }
    final alreadySet = prefs.containsKey('autoRemoveSyncedCopies');
    final pinned = await prefs.setBool(
      'autoRemoveSyncedCopies',
      alreadySet ? prefs.getBool('autoRemoveSyncedCopies') ?? true : false,
    );
    // Only commit the marker after the pin write succeeded, so a failed write
    // retries on the next launch instead of leaving an existing install on the
    // ON default with the migration reported complete.
    if (pinned) {
      await prefs.setBool(markerKey, true);
    }
  }

  /// The on-phone audio policy (ruling David 2026-11-29). [localAudioRecent] keeps the last 7 days
  /// of confirmed audio, up to 2 GB, so recent conversations play from the phone. Empty is the
  /// legacy behaviour (Auto-Remove Synced Copies) that upgraded installs keep. "Always" is
  /// [unlimitedLocalStorageEnabled], under either policy.
  static const localAudioRecent = 'recent';
  String get localAudioRetention => getString('localAudioRetention');
  set localAudioRetention(String value) => saveString('localAudioRetention', value);

  /// The 7-day / 2 GB policy governs this install's confirmed audio ("Always" is off).
  bool get localAudioRecentPolicy => localAudioRetention == localAudioRecent && !unlimitedLocalStorageEnabled;

  /// New installs only: decided on the first launch that runs this build, like
  /// [migrateAutoRemoveSyncedCopiesDefault]. Not yet onboarded means a new install, which gets the
  /// 7-day policy; an onboarded install is an upgrade and keeps its current behaviour.
  Future<void> migrateLocalAudioRetentionDefault() async {
    const markerKey = 'localAudioRetentionDefaultMigrated';
    final prefs = _preferences;
    // Cleared onboarding on this phone is not a new install. Preserve even an absent choice.
    if (prefs == null || recordingBoundaryPending || prefs.containsKey(recordingBoundaryKey)) return;
    if (prefs.getBool(markerKey) ?? false) return;
    if (!(prefs.getBool('onboardingCompleted') ?? false)) {
      // Policy first, marker second, so a crash re-runs instead of half-applying.
      if (!await prefs.setString('localAudioRetention', localAudioRecent)) return;
    }
    await prefs.setBool(markerKey, true);
  }

  /// Retention window, in days, for synced phone-local copies.
  int get autoRemoveSyncedCopiesDays => getInt('autoRemoveSyncedCopiesDays', defaultValue: 30);

  set autoRemoveSyncedCopiesDays(int value) => saveInt('autoRemoveSyncedCopiesDays', value);

  set unlimitedLocalStorageEnabled(bool value) => saveBool('unlimitedLocalStorageEnabled', value);

  // Whether connected device supports new multi-file storage sync (persisted so it works when disconnected)
  bool get deviceSupportsMultiFileSync => getBool('deviceSupportsMultiFileSync');

  set deviceSupportsMultiFileSync(bool value) => saveBool('deviceSupportsMultiFileSync', value);

  bool get hasSpeakerProfile => getBool('hasSpeakerProfile');

  set hasSpeakerProfile(bool value) => saveBool('hasSpeakerProfile', value);

  bool get showDiscardedMemories => getBool('showDiscardedMemories', defaultValue: false);

  set showDiscardedMemories(bool value) => saveBool('showDiscardedMemories', value);

  /// `tooShort` or `discardedOnly` while Home should explain a missing conversation.
  String get homeEmptyExplanation => getString('homeEmptyExplanation');

  set homeEmptyExplanation(String value) => saveString('homeEmptyExplanation', value);

  bool get discardedOnlyExplained => getBool('discardedOnlyExplained');

  set discardedOnlyExplained(bool value) => saveBool('discardedOnlyExplained', value);

  /// Home's sample conversation is gone for good for [ownerUid] on this device: dismissed, or a real
  /// conversation arrived. No account means retired.
  bool homeSampleConversationRetired(String ownerUid) =>
      ownerUid.isEmpty || getBool(_userScopedKey('homeSampleConversationRetired', ownerUid));

  Future<void> retireHomeSampleConversation(String ownerUid) async {
    if (ownerUid.isEmpty) return;
    await saveBool(_userScopedKey('homeSampleConversationRetired', ownerUid), true);
  }

  // Transcription settings (cached for fast preload)
  bool get cachedSingleLanguageMode => getBool('cachedSingleLanguageMode');

  set cachedSingleLanguageMode(bool value) => saveBool('cachedSingleLanguageMode', value);

  List<String> get cachedTranscriptionVocabulary => getStringList('cachedTranscriptionVocabulary');

  set cachedTranscriptionVocabulary(List<String> value) => saveStringList('cachedTranscriptionVocabulary', value);

  // User primary language preferences
  String get userPrimaryLanguage => getString('userPrimaryLanguage');

  set userPrimaryLanguage(String value) => saveString('userPrimaryLanguage', value);

  // Last served picker options, JSON name -> code.
  String get cachedAvailableLanguages => getString('cachedAvailableLanguages');

  set cachedAvailableLanguages(String value) => saveString('cachedAvailableLanguages', value);

  bool get hasSetPrimaryLanguage => getBool('hasSetPrimaryLanguage');

  set hasSetPrimaryLanguage(bool value) => saveBool('hasSetPrimaryLanguage', value);

  String get pendingPrimaryLanguage => getString(_pendingPrimaryLanguageKey(uid));

  String _pendingPrimaryLanguageKey(String ownerUid) => _userScopedKey('pendingPrimaryLanguage', ownerUid);

  Future<bool> queuePrimaryLanguage(String language) => saveString(_pendingPrimaryLanguageKey(uid), language);

  Future<bool> clearPendingPrimaryLanguage() => remove(_pendingPrimaryLanguageKey(uid));

  int _primaryLanguageWriteRevision = 0;
  int get primaryLanguageWriteRevision => _primaryLanguageWriteRevision;

  Future<bool> savePrimaryLanguage(String language) async {
    _primaryLanguageWriteRevision++;
    final writes =
        await Future.wait([saveString('userPrimaryLanguage', language), saveBool('hasSetPrimaryLanguage', true)]);
    return writes.every((saved) => saved);
  }

  int get currentStorageBytes => getInt('currentStorageBytes');

  set currentStorageBytes(int value) => saveInt('currentStorageBytes', value);

  int get previousStorageBytes => getInt('previousStorageBytes');

  set previousStorageBytes(int value) => saveInt('previousStorageBytes', value);

  int get enabledAppsCount => appsList.where((element) => element.enabled).length;

  int get enabledAppsIntegrationsCount =>
      appsList.where((element) => element.enabled && element.worksExternally()).length;

  // An opt-out made before the cloud warning, or on a phone-only row, must not hide it.
  bool get showCloudConversationDeleteConfirmation =>
      getBool('showCloudConversationDeleteConfirmation', defaultValue: true);

  set showCloudConversationDeleteConfirmation(bool value) => saveBool('showCloudConversationDeleteConfirmation', value);

  bool get showConversationDeleteConfirmation {
    if (!getBool('conversationDeleteCascadeMigrated')) {
      saveBool('conversationDeleteCascadeMigrated', true);
      saveBool('showConversationDeleteConfirmation', true);
      return true;
    }
    return getBool('showConversationDeleteConfirmation', defaultValue: true);
  }

  set showConversationDeleteConfirmation(bool value) => saveBool("showConversationDeleteConfirmation", value);

  bool get showActionItemDeleteConfirmation => getBool('showActionItemDeleteConfirmation', defaultValue: true);

  set showActionItemDeleteConfirmation(bool value) => saveBool('showActionItemDeleteConfirmation', value);

  bool get showGetOmiCard => getBool('showGetOmiCard', defaultValue: true);

  set showGetOmiCard(bool value) => saveBool('showGetOmiCard', value);

  List<T> _decodeCachedList<T>(String key, T Function(Map<String, dynamic> json) fromJson) {
    final items = <T>[];
    for (final encoded in getStringList(key)) {
      try {
        final decoded = jsonDecode(encoded);
        if (decoded is Map<String, dynamic>) {
          items.add(fromJson(decoded));
        } else {
          Logger.debug('Skipping unreadable ${key.split(':').first} entry: ${decoded.runtimeType}');
        }
      } catch (e) {
        Logger.debug('Skipping unreadable ${key.split(':').first} entry: ${e.runtimeType}');
      }
    }
    return items;
  }

  List<App> get appsList => _decodeCachedList('appsList', (json) => App.fromJson(json));

  set appsList(List<App> value) {
    final List<String> apps = value.map((e) => jsonEncode(e.toJson())).toList();
    saveStringList('appsList', apps);
  }

  enableApp(String value) {
    final List<App> apps = appsList;
    App? app = apps.firstWhereOrNull((element) => element.id == value);
    if (app != null) {
      app.enabled = true;
      appsList = apps;
    }
  }

  disableApp(String value) {
    final List<App> apps = appsList;
    App? app = apps.firstWhereOrNull((element) => element.id == value);
    if (app != null) {
      app.enabled = false;
      appsList = apps;
    }
  }

  String get selectedChatAppId => getString('selectedChatAppId2', defaultValue: 'no_selected');

  set selectedChatAppId(String value) => saveString('selectedChatAppId2', value);

  /// Composer text kept across app close/kill. Cleared only after a send is
  /// accepted, so a failed or interrupted send still restores on reopen.
  String get chatMessageDraft => getString('chatMessageDraft', defaultValue: '');

  set chatMessageDraft(String value) => saveString('chatMessageDraft', value);

  String get lastUsedSummarizationAppId => getString('lastUsedSummarizationAppId');

  set lastUsedSummarizationAppId(String value) => saveString('lastUsedSummarizationAppId', value);

  String get preferredSummarizationAppId => getString('preferredSummarizationAppId');

  set preferredSummarizationAppId(String value) => saveString('preferredSummarizationAppId', value);

  List<ServerConversation> get cachedConversations {
    final ownerUid = uid;
    if (ownerUid.isEmpty || cachedConversationsOwner != ownerUid) return [];
    return _excludeConfirmedConversationDeletes(_decodeCachedList('cachedConversations', ServerConversation.fromJson));
  }

  set cachedConversations(List<ServerConversation> value) {
    _cachedConversationsGeneration++;
    final conversations = encodeConversationCacheSnapshot(_excludeConfirmedConversationDeletes(value));
    saveStringList('cachedConversations', conversations);
    saveInt(_cachedConversationsUpdatedAtKey, clock.now().millisecondsSinceEpoch);
    saveString(_cachedConversationsOwnerKey, uid);
  }

  /// The account [cachedConversations] holds rows for. Every writer sets it after the rows, so a
  /// write a kill cut short leaves the previous stamp or none, and Home shows the skeleton rather
  /// than rows of an account that may no longer be signed in.
  static const String _cachedConversationsOwnerKey = 'cachedConversationsOwner';
  static const String _cachedConversationsUpdatedAtKey = 'cachedConversationsUpdatedAt';

  String get cachedConversationsOwner => getString(_cachedConversationsOwnerKey);

  /// When [cachedConversations] was last written from a server snapshot for the current account.
  DateTime? get cachedConversationsUpdatedAt {
    final ownerUid = uid;
    if (ownerUid.isEmpty || cachedConversationsOwner != ownerUid) return null;
    final ms = getInt(_cachedConversationsUpdatedAtKey);
    return ms > 0 ? DateTime.fromMillisecondsSinceEpoch(ms) : null;
  }

  /// Whether Home can count on rows for [ownerUid] before reading them. True only for a cache this
  /// account wrote: one from before accounts were stamped, or another account's, is not.
  bool hasCachedConversationsFor(String ownerUid) =>
      ownerUid.isNotEmpty && cachedConversationsOwner == ownerUid && getStringList('cachedConversations').isNotEmpty;

  /// Bumped by every cache write and by [clear]; an older background write
  /// never lands over a newer write or a sign-out clear.
  static int _cachedConversationsGeneration = 0;
  // Clear/init invalidate reads even while their asynchronous cleanup is still
  // running. Ordinary cache refreshes may instead retry the latest snapshot.
  static int _conversationCacheReadSession = 0;
  static final _confirmedConversationDeletes = <String>{};

  /// Set by the phone's recording ledger. Records on the recordings of a deleted conversation that they
  /// must not be sent again; while it answers false the persisted deletion marker stays and fences them.
  static Future<bool> Function(String ownerUid, String conversationId)? settleDeletedConversationAudio;

  /// Set by the phone's recording ledger. Lets go of the recordings that no saved deletion holds any more.
  static Future<void> Function(String ownerUid)? releaseKeptConversationAudio;

  int get conversationCacheSession => _conversationCacheReadSession;

  /// Invalidates queued work even on a rapid sign-out and sign-in to the same uid.
  int get accountSession => _conversationCacheReadSession;

  /// Equal (`==`) between two reads only if [cachedConversations] would return the same rows: every
  /// write stores a new list object, the counters cover clear and init, and the owner's persisted
  /// evictions are the deletion filter's input.
  Object get cachedConversationsRevision {
    final ownerUid = uid;
    final p = _preferences;
    return (
      _cachedConversationsGeneration,
      _conversationCacheReadSession,
      ownerUid,
      p?.get(_conversationCacheEvictionKey(ownerUid)),
      p?.get('cachedConversations'),
      p?.get('cachedMemories'),
      p?.get('migratedMemories'),
    );
  }

  /// In-memory confirmations are cleared by [init]; the owner's persisted evictions are what keep a
  /// confirmed delete hidden across a restart, so both are read (as [_excludeConfirmedConversationDeletes] does).
  bool isConversationDeleteConfirmed(String id) {
    if (_confirmedConversationDeletes.contains(id)) return true;
    final ownerUid = uid;
    return ownerUid.isNotEmpty && getStringList(_conversationCacheEvictionKey(ownerUid)).contains(id);
  }

  /// Fence stale writers and persist the confirmed deletion before cache eviction.
  Future<void> recordConfirmedConversationDelete(String id, {DeletedConversationTime? time}) async {
    if (_confirmedConversationDeletes.add(id)) _cachedConversationsGeneration++;
    final ownerUid = uid;
    if (ownerUid.isEmpty) return;
    try {
      final saved = await Future.wait([
        _persistConversationCacheEviction(ownerUid, id),
        if (time != null) _saveDeletedConversationTime(ownerUid, id, time),
      ]);
      if (saved.first) return;
    } catch (error) {
      Logger.debug('Conversation deletion marker write failed: ${error.runtimeType}');
      return;
    }
    Logger.debug('Conversation deletion marker write was rejected');
  }

  @visibleForTesting
  // Raw JSON character budget, so one long transcript also uses the worker.
  static int cachedConversationsBackgroundDecodeThreshold = 64 * 1024;

  /// Restore full history off the UI isolate. A cleared/replaced account never
  /// receives an old completion; a racing cache write gets one fresh attempt.
  /// The synchronous getter remains available to compatibility-only callers.
  Future<List<ServerConversation>> loadCachedConversations({String? expectedOwnerUid}) async {
    final session = _conversationCacheReadSession;
    final ownerUid = uid;
    bool current() {
      final expectedOwner = expectedOwnerUid;
      return session == _conversationCacheReadSession &&
          uid == ownerUid &&
          (expectedOwner == null || (expectedOwner == ownerUid && hasCachedConversationsFor(expectedOwner)));
    }

    if (!current()) return [];
    for (var attempt = 0; attempt < 2; attempt++) {
      final generation = _cachedConversationsGeneration;
      // The legacy cache has no account stamp. Only the compatibility reader may migrate it;
      // production Home reads request an owner and must use the stamped snapshot only.
      final legacy =
          expectedOwnerUid == null && getBool('migratedMemories') && getStringList('cachedMemories').isNotEmpty;
      final key = legacy ? 'cachedMemories' : 'cachedConversations';
      final encoded = List<String>.of(getStringList(key));
      var decoded =
          await decodeConversationCacheOffUi(encoded, threshold: cachedConversationsBackgroundDecodeThreshold);
      if (!current()) return [];
      if (generation != _cachedConversationsGeneration) {
        if (legacy) return []; // Never retry an old migration over a newer cache writer.
        continue;
      }
      for (final type in decoded.unreadableTypes) {
        Logger.debug('Skipping unreadable $key entry: $type');
      }
      if (legacy) {
        // Use the existing guarded migration writer, and refuse a newer
        // write/clear after its await too.
        final migrationGeneration = generation + 1;
        await cacheConversations(decoded.conversations);
        if (!current()) return [];
        if (_cachedConversationsGeneration != migrationGeneration) return [];
        // The old getter reads the just-written modern wire form. Preserve
        // that normalization instead of returning pre-round-trip legacy rows.
        final normalized = List<String>.of(getStringList('cachedConversations'));
        decoded =
            await decodeConversationCacheOffUi(normalized, threshold: cachedConversationsBackgroundDecodeThreshold);
        if (!current()) return [];
        if (_cachedConversationsGeneration != migrationGeneration) return [];
        await saveBool('migratedMemories', true);
        if (!current()) return [];
        if (_cachedConversationsGeneration != migrationGeneration) return [];
      }
      if (!current()) return [];
      return _excludeConfirmedConversationDeletes(decoded.conversations);
    }
    // Concurrent live rows are reconciled by the provider. Never publish a
    // superseded cache snapshot merely to complete a best-effort fallback.
    return [];
  }

  @visibleForTesting
  static int cachedConversationsBackgroundEncodeThreshold = 20;

  // Static, so the worker carries only its input: see [offUiIsolate].
  static Future<Map<String, List<String>>> _evictFromCacheOffUi(Map<String, List<String>> snapshots, String id) =>
      offUiIsolate(
          () => {
                for (final entry in snapshots.entries) entry.key: entry.value.where((row) => !_hasId(row, id)).toList(),
              },
          size: snapshots.values.expand((rows) => rows).fold<int>(0, (total, row) => total + row.length),
          threshold: cachedConversationsBackgroundDecodeThreshold,
          debugName: 'conversation_cache_evict');

  /// Same as the [cachedConversations] setter, but encodes a large list off the
  /// UI isolate. Rows are stored as Home draws them, without transcripts.
  ///
  /// Pass [updatedAt] when writing a fresh server snapshot; omit it for local
  /// cache maintenance (merges, visibility patches) so an existing sync timestamp
  /// for the same account is preserved and an absent one is never invented.
  Future<void> cacheConversations(List<ServerConversation> value, {DateTime? updatedAt}) async {
    final generation = ++_cachedConversationsGeneration;
    final session = _conversationCacheReadSession;
    final ownerUid = uid;
    final existingUpdatedAt = updatedAt == null && ownerUid.isNotEmpty && cachedConversationsOwner == ownerUid
        ? getInt(_cachedConversationsUpdatedAtKey)
        : 0;
    final resolvedUpdatedAtMs = updatedAt?.millisecondsSinceEpoch ?? (existingUpdatedAt > 0 ? existingUpdatedAt : null);
    bool current() => session == _conversationCacheReadSession && uid == ownerUid;
    final snapshot = List<ServerConversation>.of(_excludeConfirmedConversationDeletes(value));
    final encoded =
        await encodeConversationCacheOffUi(snapshot, threshold: cachedConversationsBackgroundEncodeThreshold);
    if (generation != _cachedConversationsGeneration || !current()) return;
    // Remove the old account's stamp before replacing the shared rows. If the app stops after
    // this point, the rows are unowned and cannot be painted by either account.
    if (cachedConversationsOwner.isNotEmpty) {
      if (!await remove(_cachedConversationsOwnerKey) || cachedConversationsOwner.isNotEmpty) {
        return;
      }
    }
    if (generation != _cachedConversationsGeneration || !current()) return;
    if (!await saveStringList('cachedConversations', encoded) ||
        generation != _cachedConversationsGeneration ||
        !current()) {
      return;
    }
    if (ownerUid.isNotEmpty) {
      if (resolvedUpdatedAtMs != null) {
        await saveInt(_cachedConversationsUpdatedAtKey, resolvedUpdatedAtMs);
      } else {
        await remove(_cachedConversationsUpdatedAtKey);
      }
      if (generation != _cachedConversationsGeneration || !current()) return;
      await saveString(_cachedConversationsOwnerKey, ownerUid);
    }
  }

  /// Removes a confirmed deletion from both the current cache and any legacy
  /// conversation snapshot that could seed it again on reopen. Returns whether
  /// both snapshots were evicted so the caller can retire its in-memory guard.
  Future<bool> evictCachedConversation(String id) async {
    final session = _conversationCacheReadSession;
    final ownerUid = uid;
    bool current() => session == _conversationCacheReadSession && uid == ownerUid;
    try {
      for (var attempt = 0; attempt < 2; attempt++) {
        final generation = ++_cachedConversationsGeneration;
        final snapshots = {
          'cachedConversations': getStringList('cachedConversations'),
          if (getBool('migratedMemories')) 'cachedMemories': getStringList('cachedMemories'),
        };
        final retained = await _evictFromCacheOffUi(snapshots, id);
        if (!current()) return false;
        if (generation != _cachedConversationsGeneration) continue;
        // SharedPreferences can reflect an earlier rejected write in memory.
        // Check both snapshots on disk before retiring the persisted marker.
        final writes =
            await Future.wait([for (final entry in retained.entries) saveStringList(entry.key, entry.value)]);
        if (!current()) return false;
        if (writes.any((saved) => !saved)) break;
        if (generation != _cachedConversationsGeneration) continue;
        if (ownerUid.isNotEmpty && ((await settleDeletedConversationAudio?.call(ownerUid, id)) ?? true)) {
          final key = _conversationCacheEvictionKey(ownerUid);
          final pending = getStringList(key);
          if (pending.contains(id)) {
            await saveStringList(key, pending.where((candidate) => candidate != id).toList());
          }
        }
        return true;
      }
    } catch (error) {
      Logger.debug('Conversation cache eviction failed: ${error.runtimeType}');
    }
    // Preferences can reflect an unsuccessful write in memory. Record the
    // confirmed ID separately so either stale snapshot stays hidden on restart.
    if (current() && ownerUid.isNotEmpty && !await _persistConversationCacheEviction(ownerUid, id)) {
      throw StateError('Could not persist confirmed conversation cache eviction');
    }
    return false;
  }

  String _conversationCacheEvictionKey(String ownerUid) =>
      _userScopedKey('pendingConversationCacheEvictions', ownerUid);

  Future<bool> _persistConversationCacheEviction(String ownerUid, String id) {
    final key = _conversationCacheEvictionKey(ownerUid);
    return saveStringList(key, {...getStringList(key), id}.toList());
  }

  /// The newest [_deletedTimesKept] deletions keep their time: a recording open at the deletion, or still
  /// with native code, joins the ledger later, also after a restart.
  static const _deletedTimesKept = 200;
  static (Object?, Map<String, DeletedConversationTime>) _deletedTimes = (null, const {});

  String _deletedTimesKey(String ownerUid) => _userScopedKey('deletedConversationTimes', ownerUid);

  Map<String, DeletedConversationTime> deletedConversationTimes(String ownerUid) {
    final stored = _preferences?.get(_deletedTimesKey(ownerUid));
    if (stored == null) return const {};
    if (!identical(stored, _deletedTimes.$1)) {
      _deletedTimes = (
        stored,
        {
          for (final entry in getStringList(_deletedTimesKey(ownerUid)))
            if (entry.split(' ') case [final id, ...final times])
              if (times.map(double.tryParse).toList()
                  case [final double start, final double end, final double after, final double before])
                id: (start: start, end: end, after: after, before: before),
        }
      );
    }
    return _deletedTimes.$2;
  }

  Future<bool> _saveDeletedConversationTime(String ownerUid, String id, DeletedConversationTime time) {
    final key = _deletedTimesKey(ownerUid);
    final entries = [...getStringList(key), _deletedTimeEntry(id, time)];
    return saveStringList(key, entries.sublist(max(0, entries.length - _deletedTimesKept)));
  }

  String _deletedTimeEntry(String id, DeletedConversationTime time) =>
      '$id ${time.start} ${time.end} ${time.after} ${time.before}';

  /// [kept] conversations are loaded now. One that loaded after a deletion next to it lets go of the recordings that
  /// reach it and lie partly outside the deleted time. A recording wholly inside that time stays held. One that has
  /// 90 % of a deleted time can be the deleted conversation come back under a new id, so to that time it is no
  /// neighbour.
  Future<void> keepConversationsNextToDeleted(Map<String, ({double start, double end})> kept) async {
    final ownerUid = uid;
    final saved = deletedConversationTimes(ownerUid);
    if (saved.isEmpty) return;
    final neighbours = [
      for (final MapEntry(key: id, value: card) in kept.entries)
        if (!saved.containsKey(id)) card,
    ];
    final times = saved.map((id, time) {
      var (:start, :end, :after, :before) = time;
      for (final card in neighbours) {
        final shared = min(card.end, end) - max(card.start, start);
        if (shared > 0 && shared >= 0.9 * (end - start)) continue;
        if (card.start < start) after = max(after, min(card.end, start));
        if (card.end > end) before = min(before, max(card.start, end));
      }
      return MapEntry(id, (start: start, end: end, after: after, before: before));
    });
    if (times.entries.any((entry) => saved[entry.key] != entry.value)) {
      await saveStringList(
          _deletedTimesKey(ownerUid), [for (final entry in times.entries) _deletedTimeEntry(entry.key, entry.value)]);
    }
    await releaseKeptConversationAudio?.call(ownerUid);
  }

  List<ServerConversation> _excludeConfirmedConversationDeletes(List<ServerConversation> rows) {
    final ownerUid = uid;
    final ids = {
      ..._confirmedConversationDeletes,
      if (ownerUid.isNotEmpty) ...getStringList(_conversationCacheEvictionKey(ownerUid)),
    };
    return ids.isEmpty ? rows : rows.where((row) => !ids.contains(row.id)).toList();
  }

  List<ServerMessage> get cachedMessages {
    // Older caches discarded journal provenance, so automatic cards cannot be
    // distinguished from rich replies. Rehydrate those from canonical history.
    if (getInt('cachedMessagesSchema') != 1) return [];
    return _decodeCachedList('cachedMessages', (json) => ServerMessage.fromJson(json));
  }

  set cachedMessages(List<ServerMessage> value) {
    final List<String> messages = value.map((e) => jsonEncode(e.toJson())).toList();
    saveStringList('cachedMessages', messages);
    saveInt('cachedMessagesSchema', 1);
  }

  // Pending memories - memories created offline that need to be synced
  List<Memory> get pendingMemories {
    final ownerUid = uid;
    if (ownerUid.isEmpty) return [];
    _scopeLegacyUserData(ownerUid);
    final deleted = confirmedMemoryDeletionIds;
    return _decodeCachedList(
      _userScopedKey('pendingMemories', ownerUid),
      (json) => Memory.fromJson(json),
    ).where((memory) => memory.uid == ownerUid && !deleted.contains(memory.id)).toList();
  }

  set pendingMemories(List<Memory> value) {
    final ownerUid = uid;
    if (ownerUid.isEmpty) return;
    final deleted = confirmedMemoryDeletionIds;
    final List<String> memories =
        value.where((row) => !deleted.contains(row.id)).map((row) => jsonEncode(row.toJson())).toList();
    saveStringList(_userScopedKey('pendingMemories', ownerUid), memories);
  }

  void addPendingMemory(Memory memory) {
    final ownerUid = uid;
    if (ownerUid.isEmpty) return;
    _scopeLegacyUserData(ownerUid);
    final key = _userScopedKey('pendingMemories', ownerUid);
    saveStringList(key, [...getStringList(key), jsonEncode(memory.toJson())]);
  }

  void removePendingMemory(String memoryId, {String? ownerUid}) {
    final owner = ownerUid ?? uid;
    if (owner.isEmpty) return;
    final key = _userScopedKey('pendingMemories', owner);
    saveStringList(key, getStringList(key).where((encoded) => !_hasId(encoded, memoryId)).toList());
  }

  static bool _hasId(String encoded, String id) {
    try {
      final decoded = jsonDecode(encoded);
      return decoded is Map<String, dynamic> && decoded['id'] == id;
    } catch (e) {
      return false;
    }
  }

  void clearPendingMemories() {
    final ownerUid = uid;
    if (ownerUid.isEmpty) return;
    saveStringList(_userScopedKey('pendingMemories', ownerUid), []);
  }

  List<Person> get cachedPeople => _decodeCachedList('cachedPeople', (json) => Person.fromJson(json));

  set cachedPeople(List<Person> value) {
    final List<String> people = value.map((e) => jsonEncode(e.toJson())).toList();
    saveStringList('cachedPeople', people);
  }

  bool get cachedPeopleStatsTruncated => _preferences?.get('cachedPeopleStatsTruncated') == true;

  set cachedPeopleStatsTruncated(bool value) => saveBool('cachedPeopleStatsTruncated', value);

  addCachedPerson(Person person) {
    final List<Person> people = cachedPeople;
    people.add(person);
    cachedPeople = people;
  }

  removeCachedPerson(String personId) {
    final List<Person> people = cachedPeople;
    Person? person = people.firstWhereOrNull((p) => p.id == personId);
    if (person != null) {
      people.remove(person);
      cachedPeople = people;
    }
  }

  replaceCachedPerson(Person person) {
    final List<Person> people = cachedPeople;
    Person? oldPerson = people.firstWhereOrNull((p) => p.id == person.id);
    if (oldPerson != null) {
      people.remove(oldPerson);
      people.add(person);
      cachedPeople = people;
    }
  }

  // Speaker label recency — person id -> epoch millis of the last speaker
  // assignment made from the tag-speaker sheet. Used to surface recently
  // tagged people first. Format: { "personId": 1712345678000 }
  Map<String, int> get speakerLabelLastUsedMs {
    final encoded = getString('speaker_label_last_used_ms');
    if (encoded.isEmpty) return {};
    try {
      final decoded = jsonDecode(encoded) as Map<String, dynamic>;
      return decoded.map((key, value) => MapEntry(key, (value as num).toInt()));
    } catch (e) {
      return {};
    }
  }

  set speakerLabelLastUsedMs(Map<String, int> value) {
    saveString('speaker_label_last_used_ms', jsonEncode(value));
  }

  /// The conversation player's speed (1×, 1.5× or 2×), kept across conversations. Any other stored
  /// value plays at 1×.
  double get playbackSpeed => getDouble('playbackSpeed', defaultValue: 1.0);

  set playbackSpeed(double value) => saveDouble('playbackSpeed', value);

  /// The one-time "label all speakers, then tap Done" tip has been shown on this install.
  bool get speakerLabelingTipShown => getBool('speakerLabelingTipShown');

  set speakerLabelingTipShown(bool value) => saveBool('speakerLabelingTipShown', value);

  ServerConversation? get modifiedConversationDetails {
    final String conversation = getString('modifiedConversationDetails');
    if (conversation.isEmpty) return null;
    try {
      final decoded = jsonDecode(conversation);
      if (decoded is Map<String, dynamic>) return ServerConversation.fromJson(decoded);
      Logger.debug('Skipping unreadable modifiedConversationDetails: ${decoded.runtimeType}');
    } catch (e) {
      Logger.debug('Skipping unreadable modifiedConversationDetails: ${e.runtimeType}');
    }
    return null;
  }

  set modifiedConversationDetails(ServerConversation? value) {
    saveString('modifiedConversationDetails', value == null ? '' : jsonEncode(value.toJson()));
  }

  set calendarPermissionAlreadyRequested(bool value) => saveBool('calendarPermissionAlreadyRequested', value);

  bool get calendarPermissionAlreadyRequested => getBool('calendarPermissionAlreadyRequested');

  set calendarEnabled(bool value) => saveBool('calendarEnabled', value);

  bool get calendarEnabled => getBool('calendarEnabled');

  //--------------------------------- Auth ------------------------------------//

  String get authToken => _authTokenCache;

  set authToken(String value) {
    _authTokenCache = value;
    if (value.isEmpty) {
      unawaited(_deleteSecureAuthToken());
    } else {
      unawaited(_writeSecureAuthToken(value));
      unawaited(_syncNativeAuthToken(value));
    }
  }

  /// Forgets a token that expired while its refresh failed for now (offline). Not a sign-out: Android's
  /// copy stays, because the native streamer renews that one itself and may hold a newer token.
  void dropExpiredAuthToken() {
    _authTokenCache = '';
    unawaited(_deleteSecureAuthToken(keepNativeMirror: true));
  }

  int get tokenExpirationTime => getInt('tokenExpirationTime');

  set tokenExpirationTime(int value) => saveInt('tokenExpirationTime', value);

  String get email => getString('email');

  set email(String value) => saveString('email', value);

  String get givenName => getString('givenName');

  set givenName(String value) => saveString('givenName', value);

  String get familyName => getString('familyName');

  set familyName(String value) => saveString('familyName', value);

  String get fullName => '$givenName $familyName'.trim();

  /// Clears persisted user identity and server-backed display caches while
  /// preserving device, onboarding, permissions, and offline recording state.
  void clearUserDisplayCache() {
    final ownerUid = uid;
    authToken = '';
    tokenExpirationTime = 0;
    uid = '';
    email = '';
    givenName = '';
    familyName = '';
    clearAccountDisplayData(ownerUid);
  }

  /// A direct account switch may already have installed the new credentials.
  /// Drop the previous account's display data without touching those credentials.
  void clearAccountDisplayData(String ownerUid) {
    _scopeLegacyUserData(ownerUid);
    _conversationCacheReadSession++;
    cachedConversations = <ServerConversation>[];
    cachedMessages = <ServerMessage>[];
    cachedPeople = <Person>[];
    cachedPeopleStatsTruncated = false;
    appsList = <App>[];
    modifiedConversationDetails = null;
    cachedSingleLanguageMode = false;
    cachedTranscriptionVocabulary = <String>[];
    userPrimaryLanguage = '';
    hasSetPrimaryLanguage = false;
    hasSpeakerProfile = false;
    selectedChatAppId = 'no_selected';
    lastUsedSummarizationAppId = '';
    preferredSummarizationAppId = '';
    calendarEnabled = false;
    _preferences?.remove('cachedMemories');
    if (ownerUid.isNotEmpty) _preferences?.remove(_userScopedKey('cachedMemories', ownerUid));
    if (ownerUid.isNotEmpty) _preferences?.remove(_userScopedKey(_yourDaysCacheKey, ownerUid));
    if (ownerUid.isNotEmpty) _preferences?.remove(leadAgentKey(ownerUid));
    _preferences?.remove(_cachedConversationsOwnerKey);
    _preferences?.remove(_cachedConversationsUpdatedAtKey);
  }

  /// Where `LeadAgentState` keeps who has [uid]'s pendant button.
  static String leadAgentKey(String uid) => 'leadAgent/v1/keyId/$uid';

  static const String _yourDaysCacheKey = 'yourDaysCache';

  /// Your days' last answer for [ownerUid]: recap previews and day counts (JSON), never transcripts.
  String yourDaysCache(String ownerUid) => getString(_userScopedKey(_yourDaysCacheKey, ownerUid));

  Future<bool> setYourDaysCache(String ownerUid, String value) =>
      saveString(_userScopedKey(_yourDaysCacheKey, ownerUid), value);

  String _userScopedKey(String baseKey, String ownerUid) => '$baseKey:$ownerUid';

  void scopeLegacyUserDataForCurrentUser() {
    final ownerUid = uid;
    if (ownerUid.isNotEmpty) _scopeLegacyUserData(ownerUid);
  }

  void _scopeLegacyUserData(String ownerUid) {
    final preferences = _preferences;
    if (preferences == null || ownerUid.isEmpty) return;

    final pendingKey = _userScopedKey('pendingMemories', ownerUid);
    final legacyPending = preferences.getStringList('pendingMemories');
    if (legacyPending != null) {
      final scopedPending = preferences.getStringList(pendingKey) ?? const <String>[];
      preferences.setStringList(pendingKey, {...scopedPending, ...legacyPending}.toList());
    }
    preferences.remove('pendingMemories');

    final memoriesKey = _userScopedKey('cachedMemories', ownerUid);
    final legacyMemories = preferences.getStringList('cachedMemories');
    if (legacyMemories != null) {
      final scopedMemories = preferences.getStringList(memoriesKey) ?? const <String>[];
      preferences.setStringList(memoriesKey, {...scopedMemories, ...legacyMemories}.toList());
    }
    preferences.remove('cachedMemories');

    final goalsKey = _userScopedKey('goals_tracker_local_goals', ownerUid);
    final legacyGoals = preferences.getString('goals_tracker_local_goals');
    if (legacyGoals != null) {
      final scopedGoals = preferences.getString(goalsKey);
      preferences.setString(goalsKey, _mergeJsonLists(scopedGoals, legacyGoals));
    }
    preferences.remove('goals_tracker_local_goals');
  }

  String _mergeJsonLists(String? existing, String legacy) {
    try {
      final existingItems = existing == null ? <dynamic>[] : jsonDecode(existing) as List<dynamic>;
      final legacyItems = jsonDecode(legacy) as List<dynamic>;
      final merged = <String, dynamic>{};
      for (final item in [...existingItems, ...legacyItems]) {
        merged[jsonEncode(item)] = item;
      }
      return jsonEncode(merged.values.toList());
    } catch (_) {
      return existing ?? legacy;
    }
  }

  String get foundOmiSource => getString('foundOmiSource');

  set foundOmiSource(String value) => saveString('foundOmiSource', value);

  set locationPermissionRequested(bool value) => saveBool('locationPermissionRequested', value);

  bool get locationPermissionRequested => getBool('locationPermissionRequested');

  set companionAssociationPrompted(bool value) => saveBool('companionAssociationPrompted', value);

  bool get companionAssociationPrompted => getBool('companionAssociationPrompted');

  //--------------------------- Announcements ---------------------------------//

  // Last known app version - used to detect app upgrades
  // Empty string means fresh install
  String get lastKnownAppVersion => getString('lastKnownAppVersion');

  set lastKnownAppVersion(String value) => saveString('lastKnownAppVersion', value);

  // Last known firmware version - used to detect firmware upgrades
  String get lastKnownFirmwareVersion => getString('lastKnownFirmwareVersion');

  set lastKnownFirmwareVersion(String value) => saveString('lastKnownFirmwareVersion', value);

  // Last time general announcements were checked
  DateTime? get lastAnnouncementCheckTime {
    final str = getString('lastAnnouncementCheckTime');
    if (str.isEmpty) return null;
    return DateTime.tryParse(str);
  }

  set lastAnnouncementCheckTime(DateTime? value) {
    if (value == null) {
      remove('lastAnnouncementCheckTime');
    } else {
      saveString('lastAnnouncementCheckTime', value.toUtc().toIso8601String());
    }
  }

  //--------------------------- Setters & Getters -----------------------------//

  T _readOrDefault<T>(String key, T fallback) {
    final value = _preferences?.get(key);
    if (value == null) return fallback;
    if (value is T) return value as T;
    if (!PhysicalQualification.enabled) unawaited(_quarantine(key, value, reason: 'type_mismatch'));
    return fallback;
  }

  String getString(String key, {String defaultValue = ''}) =>
      PhysicalQualification.enabled ? _preferences?.getString(key) ?? defaultValue : _readOrDefault(key, defaultValue);

  int getInt(String key, {int defaultValue = 0}) =>
      PhysicalQualification.enabled ? _preferences?.getInt(key) ?? defaultValue : _readOrDefault(key, defaultValue);

  int? getIntOrNull(String key) => switch (_preferences?.get(key)) { final int v => v, _ => null };

  bool getBool(String key, {bool defaultValue = false}) =>
      PhysicalQualification.enabled ? _preferences?.getBool(key) ?? defaultValue : _readOrDefault(key, defaultValue);

  double getDouble(String key, {double defaultValue = 0.0}) =>
      PhysicalQualification.enabled ? _preferences?.getDouble(key) ?? defaultValue : _readOrDefault(key, defaultValue);

  List<String> getStringList(String key, {List<String> defaultValue = const []}) {
    if (PhysicalQualification.enabled) return _preferences?.getStringList(key) ?? defaultValue;
    final value = _preferences?.get(key);
    // A list loaded from disk is List<Object?>, not List<String>; see _isStoredStringList.
    if (value is List && value is! List<String> && _isStoredStringList(value)) return List<String>.from(value);
    return _readOrDefault(key, defaultValue);
  }

  Future<bool> saveString(String key, String value) async {
    if (key == 'uid') {
      if (_preferences?.get(key) != value && (uid.isNotEmpty || getString('batchAudioDir').contains('/.capture-'))) {
        _detachRecordingDirectory();
      }
      _appsListRevision++;
      if (value != uid) {
        _conversationCacheReadSession++;
        _confirmedConversationDeletes.clear();
      }
    }
    final changed = key == 'btDevice' && _preferences?.getString(key) != value;
    final ownerChanged = key == 'uid' && _preferences?.get(key) != value;
    final write = _preferences?.setString(key, value);
    if (ownerChanged) LocalSttCustody.accountChanged();
    LocalSttCustody.preferenceChanged(key);
    if (changed) _deviceChanges.add(null);
    _noteAccountBtDevice(key);
    return await write ?? false;
  }

  Future<bool> saveInt(String key, int value) async => await _preferences?.setInt(key, value) ?? false;

  Future<bool> saveBool(String key, bool value) async {
    final write = _preferences?.setBool(key, value);
    LocalSttCustody.preferenceChanged(key);
    return await write ?? false;
  }

  Future<bool> saveDouble(String key, double value) async => await _preferences?.setDouble(key, value) ?? false;

  Future<bool> saveStringList(String key, List<String> value) async {
    if (key == 'appsList') _appsListRevision++;
    final write = _preferences?.setStringList(key, value);
    _noteAccountBtDevice(key);
    return await write ?? false;
  }

  // Stop new files entering the old account's directory before publishing a new uid.
  void _detachRecordingDirectory() {
    for (final key in const ['batchAudioDir', originalBatchDirectoryKey]) {
      if (_preferences?.containsKey(key) == true) _preferences?.remove(key).ignore();
    }
  }

  Future<bool> remove(String key) async {
    if (key == 'uid') _detachRecordingDirectory();
    if (key == 'appsList' || key == 'uid') _appsListRevision++;
    if (key == 'uid') _conversationCacheReadSession++;
    final removal = _preferences?.remove(key);
    if (key == 'uid') LocalSttCustody.accountChanged();
    LocalSttCustody.preferenceChanged(key);
    _noteAccountBtDevice(key);
    return await removal ?? false;
  }

  static const ownerStampPendingKey = 'wal_owner_stamp_pending_uid';

  /// Server cancels still owed for recordings already deleted here. Each row names its owner.
  static const walServerCancelTombstonesKey = 'walServerCancelTombstones';

  /// [keep] (sign-out): those keys stay. The rest go one at a time, never a wipe and rewrite, so a
  /// process death part-way through never loses a kept key.
  Future<bool> clear({Set<String> keep = const {}}) => LocalSttCustody.clearAccount(() => _clear(keep));

  Future<bool> _clear(Set<String> keep) async {
    final retirementClock = _retirementClock;
    _retirementClock = null;
    _conversationCacheReadSession++;
    _detachRecordingDirectory();
    // Drop any in-flight background conversation cache write (sign-out, account deletion).
    _cachedConversationsGeneration++;
    _confirmedConversationDeletes.clear();
    _authTokenCache = '';
    await _deleteSecureAuthToken();
    await WalCoverageFileStore.purgeAllActiveOrDisk();
    _appsListRevision++;
    final prefs = _preferences;
    if (prefs == null) return false;
    await _saveRecordingBoundary(prefs, retirementClock);
    // "Use a Different Account" resets even device settings. The pending owner belongs to the
    // recording index and must survive until its stamp commits. The upload identity is the phone's,
    // not the account's: recordings still waiting here are refused under any other.
    // The reconnect display cap also belongs to this installation across accounts, and so does the
    // analytics choice: "off" stays off, also for the next account, until someone turns it on.
    final kept = {
      walServerCancelTombstonesKey,
      ...keep,
      ...phoneAudioRetentionKeys,
      recordingBoundaryKey,
      pendingRecordingBoundaryKey,
      ownerStampPendingKey,
      deviceIdHashKey,
      deviceIdHashPinnedKey,
      _pendantReconnectNudgeLastShownKey,
      AnalyticsChoice.key,
    };
    for (final key in prefs.getKeys().difference(kept).difference(await recordingChoicesToKeep())) {
      if (isRecordingWaitsKey(key) || key == 'supportChatLogin') continue;
      final removal = prefs.remove(key);
      _noteAccountBtDevice(key);
      await removal;
    }
    if (pausedSince != null) {
      await prefs.setInt(_pauseLeftBehindKey, LegacyPauseWindowStore.nowSeconds());
    }
    await retainRecordingParks(prefs);
    return true;
  }
}
