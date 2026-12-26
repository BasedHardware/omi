import 'dart:async';
import 'package:flutter/material.dart';
import 'package:omi/services/pendant_journal/runtime.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';

import 'package:awesome_notifications/awesome_notifications.dart';

import 'package:omi/backend/http/api/privacy.dart';
import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/geolocation.dart';
import 'package:omi/app_globals.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/notifications.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';

/// The user-facing name of a data protection level id from the backend
/// (`enhanced`, `e2ee`). An unknown id is shown as-is rather than hidden.
String dataProtectionLevelLabel(AppLocalizations l10n, String level) {
  switch (level) {
    case 'enhanced':
      return l10n.secureEncryption;
    case 'e2ee':
      return l10n.endToEndEncryption;
    default:
      return level;
  }
}

class UserProvider with ChangeNotifier {
  static const int _migrationNotificationId = 1337;

  /// Fetches the server's private-cloud-sync flag. Returns `null` on a failed
  /// fetch so the loader can preserve the last known state. Injectable for tests.
  final Future<bool?> Function() _privateCloudSyncFetcher;
  final PendantJournal _pendantJournal;

  /// Persists the private-cloud-sync flag. Returns `false` when the write did
  /// not take effect (no response / non-200 / status != ok). Injectable for tests.
  final Future<bool> Function(bool value, {bool Function()? canSend}) _privateCloudSyncSetter;
  final AuthService? Function() _privateCloudSyncAuthority;

  /// Fetches the training-data opt-in record. Returns `null` on a failed fetch
  /// so the loader can preserve the last known state. Injectable for tests.
  final Future<Map<String, dynamic>?> Function() _trainingDataFetcher;

  /// Fetches the transcription preferences. Returns `null` on a failed fetch
  /// so the loader can keep the cached values. Injectable for tests.
  final Future<Map<String, dynamic>?> Function() _transcriptionPreferencesFetcher;

  /// Saves the custom vocabulary, replacing the whole list on the server.
  /// Returns `false` when the write did not take effect. Injectable for tests.
  final Future<bool> Function(List<String> vocabulary) _vocabularySetter;

  UserProvider({
    PendantJournal? pendantJournal,
    Future<bool?> Function()? privateCloudSyncFetcher,
    Future<bool> Function(bool value)? privateCloudSyncSetter,
    AuthService? privateCloudSyncAuth,
    Future<Map<String, dynamic>?> Function()? trainingDataFetcher,
    Future<Map<String, dynamic>?> Function()? transcriptionPreferencesFetcher,
    Future<bool> Function(List<String> vocabulary)? vocabularySetter,
  })  : _pendantJournal = pendantJournal ?? PendantJournal.instance,
        _privateCloudSyncFetcher = privateCloudSyncFetcher ?? getPrivateCloudSyncEnabled,
        _privateCloudSyncSetter = privateCloudSyncSetter == null
            ? setPrivateCloudSyncEnabled
            : ((value, {canSend}) => privateCloudSyncSetter(value)),
        _privateCloudSyncAuthority =
            (() => privateCloudSyncAuth ?? (privateCloudSyncSetter == null ? AuthService.instance : null)),
        _trainingDataFetcher = trainingDataFetcher ?? getTrainingDataOptIn,
        _transcriptionPreferencesFetcher = transcriptionPreferencesFetcher ?? getTranscriptionPreferences,
        _vocabularySetter = vocabularySetter ?? ((vocabulary) => setTranscriptionPreferences(vocabulary: vocabulary));

  String _dataProtectionLevel = 'standard';
  bool _isLoading = false;
  bool _privateCloudSyncEnabled = false;

  /// True once the server has answered for [privateCloudSyncEnabled] this session; until then the
  /// value is a default, and nothing may tell the user that cloud audio is off.
  bool _privateCloudSyncKnown = false;
  bool _privateCloudSyncSaving = false;
  bool _trainingDataOptedIn = false;
  String? _trainingDataStatus;

  bool _isMigrating = false;
  bool _migrationFailed = false;
  List<MigrationRequest> _migrationQueue = [];
  int _processedCount = 0;
  String _migrationMessage = '';

  // New properties for enhanced UX
  String _sourceLevel = '';
  String _targetLevel = '';
  DateTime? _startTime;

  Geolocation? _lastKnownLocation;

  // Transcription preferences
  bool _singleLanguageMode = false;
  List<String> _transcriptionVocabulary = [];

  // Whether _transcriptionVocabulary came from the server. Until then it is the
  // cached copy, which is empty after a reinstall or sign-out and out of date
  // after an edit on another device.
  bool _transcriptionVocabularyLoaded = false;

  // Loading states for transcription settings
  bool _isUpdatingSingleLanguageMode = false;
  bool _isUpdatingVocabulary = false;
  int _sessionGeneration = 0;

  /// Numbers each read of the setting when it starts and each write when it ends.
  int _privateCloudSyncRevision = 0;

  /// The one whose answer is shown. An older answer never replaces it.
  int _privateCloudSyncApplied = 0;

  Timer? _journalRetry;
  int _journalDelayMinutes = 1;

  @override
  void dispose() {
    _sessionGeneration++;
    _journalRetry?.cancel();
    super.dispose();
  }

  // Transcription preferences getters
  bool get singleLanguageMode => _singleLanguageMode;
  List<String> get transcriptionVocabulary => _transcriptionVocabulary;
  bool get isUpdatingSingleLanguageMode => _isUpdatingSingleLanguageMode;
  bool get isUpdatingVocabulary => _isUpdatingVocabulary;

  String get dataProtectionLevel => _dataProtectionLevel;
  bool get isLoading => _isLoading;
  bool get privateCloudSyncEnabled => _privateCloudSyncEnabled;
  bool get privateCloudSyncKnown => _privateCloudSyncKnown;
  bool get privateCloudSyncSaving => _privateCloudSyncSaving;
  bool get trainingDataOptedIn => _trainingDataOptedIn;
  String? get trainingDataStatus => _trainingDataStatus;
  bool get isMigrating => _isMigrating;
  bool get migrationFailed => _migrationFailed;
  int get migrationTotalCount => _migrationQueue.length;
  int get migrationProcessedCount => _processedCount;
  String get migrationMessage => _migrationMessage;
  String get sourceLevel => _sourceLevel;
  String get targetLevel => _targetLevel;

  void clearUserData() {
    SyncUploadGate.confirmAccountSync(SharedPreferencesUtil().uid, false);
    _journalRetry?.cancel();
    _journalDelayMinutes = 1;
    _sessionGeneration++;
    _dataProtectionLevel = 'standard';
    _isLoading = false;
    _privateCloudSyncEnabled = false;
    _privateCloudSyncKnown = false;
    _privateCloudSyncSaving = false;
    _trainingDataOptedIn = false;
    _trainingDataStatus = null;
    _isMigrating = false;
    _migrationFailed = false;
    _migrationQueue = [];
    _processedCount = 0;
    _migrationMessage = '';
    _sourceLevel = '';
    _targetLevel = '';
    _startTime = null;
    _lastKnownLocation = null;
    _singleLanguageMode = false;
    _transcriptionVocabulary = [];
    _transcriptionVocabularyLoaded = false;
    _isUpdatingSingleLanguageMode = false;
    _isUpdatingVocabulary = false;
    notifyListeners();
  }

  String get migrationETA {
    final ctx = globalNavigatorKey.currentContext;
    if (_processedCount == 0 || _startTime == null || migrationTotalCount == 0) {
      return ctx?.l10n.calculatingETA ?? 'Calculating...';
    }
    final elapsed = DateTime.now().difference(_startTime!);
    if (elapsed.inSeconds < 2) {
      return ctx?.l10n.calculatingETA ?? 'Calculating...';
    }
    final timePerObject = elapsed.inMilliseconds / _processedCount;
    final remainingObjects = migrationTotalCount - _processedCount;
    final remainingMilliseconds = (timePerObject * remainingObjects).round();
    final remainingDuration = Duration(milliseconds: remainingMilliseconds);

    if (remainingDuration.inMinutes > 1) {
      return ctx?.l10n.aboutMinutesRemaining(remainingDuration.inMinutes) ??
          'About ${remainingDuration.inMinutes} minutes remaining';
    } else if (remainingDuration.inSeconds > 10) {
      return ctx?.l10n.aboutAMinuteRemaining ?? 'About a minute remaining';
    } else if (remainingObjects > 0) {
      return ctx?.l10n.almostDone ?? 'Almost done...';
    }
    return '';
  }

  String _getMigrationItemName(String type) {
    final ctx = globalNavigatorKey.currentContext;
    switch (type) {
      case 'conversation':
        return ctx?.l10n.conversations.toLowerCase() ?? 'conversations';
      case 'memory':
        return ctx?.l10n.memories.toLowerCase() ?? 'memories';
      case 'chat':
        return ctx?.l10n.chatsLowercase ?? 'chats';
      default:
        return ctx?.l10n.dataLowercase ?? 'data';
    }
  }

  Future<void> initialize() async {
    final generation = _sessionGeneration;
    _isLoading = true;

    // Preload from SharedPreferences for instant UI
    _preloadFromCache();
    notifyListeners();

    try {
      final userProfile = await PrivacyApi.getUserProfile();
      if (generation != _sessionGeneration) return;
      _dataProtectionLevel = userProfile['data_protection_level'] ?? 'standard';

      // Load private cloud sync status
      await _loadPrivateCloudSyncStatus(generation);
      if (generation != _sessionGeneration) return;

      // Load training data opt-in status
      await _loadTrainingDataOptIn(generation);
      if (generation != _sessionGeneration) return;

      // Load transcription preferences (will sync with API and update cache)
      await _loadTranscriptionPreferences(generation);
      if (generation != _sessionGeneration) return;

      final migrationStatus = userProfile['migration_status'];
      if (migrationStatus != null && migrationStatus['status'] == 'in_progress') {
        final targetLevel = migrationStatus['target_level'];
        if (targetLevel != null) {
          Future.microtask(() {
            if (generation == _sessionGeneration) updateDataProtectionLevel(targetLevel);
          });
        }
      }
    } catch (e, stackTrace) {
      Logger.error('Failed to initialize UserProvider: $e\n$stackTrace');
    } finally {
      if (generation == _sessionGeneration) {
        _isLoading = false;
        notifyListeners();
      }
    }
  }

  void _preloadFromCache() {
    final prefs = SharedPreferencesUtil();
    _singleLanguageMode = prefs.cachedSingleLanguageMode;
    _transcriptionVocabulary = prefs.cachedTranscriptionVocabulary;
  }

  void _syncToCache() {
    final prefs = SharedPreferencesUtil();
    prefs.cachedSingleLanguageMode = _singleLanguageMode;
    prefs.cachedTranscriptionVocabulary = _transcriptionVocabulary;
  }

  /// Reads the cloud audio setting from the server and tells listeners. People and the tag outcome
  /// card call it so they can say why a voice was not learned.
  Future<void> loadPrivateCloudSyncStatus() async {
    final generation = _sessionGeneration;
    await _loadPrivateCloudSyncStatus(generation);
    if (generation == _sessionGeneration) notifyListeners();
  }

  Future<void> _loadPrivateCloudSyncStatus(int generation) async {
    final owner = SharedPreferencesUtil().uid;
    final session = SharedPreferencesUtil().accountSession;
    final revision = ++_privateCloudSyncRevision;
    try {
      final enabled = await _privateCloudSyncFetcher();
      if (generation != _sessionGeneration ||
          revision < _privateCloudSyncApplied ||
          session != SharedPreferencesUtil().accountSession) {
        return;
      }
      // A failed fetch returns null — keep the last known state instead of
      // flipping the toggle off, which would misreport cloud sync as disabled
      // (and lose recordings the user meant to keep) on a transient error.
      if (enabled != null) {
        _privateCloudSyncApplied = revision;
        _privateCloudSyncEnabled = enabled;
        SyncUploadGate.confirmAccountSync(owner, enabled);
        _privateCloudSyncKnown = true;
        if (owner.isNotEmpty) {
          await SharedPreferencesUtil().saveString(
            'nativeBackgroundPrivateCloudSyncUid',
            owner,
          );
          await SharedPreferencesUtil().saveBool(
            'nativeBackgroundPrivateCloudSyncEnabled',
            enabled,
          );
        }
      }
    } catch (e) {
      if (generation != _sessionGeneration) return;
      Logger.error('Failed to load private cloud sync status: $e');
      // Keep the cached value on error, don't reset.
    }
    if (generation == _sessionGeneration) unawaited(_resumePendantJournal(generation));
  }

  Future<void> _resumePendantJournal(int generation) async {
    _journalRetry?.cancel();
    if (_privateCloudSyncKnown && !_privateCloudSyncEnabled) return;
    final owner = SharedPreferencesUtil().uid;
    if (owner.isEmpty) return;
    bool current() => generation == _sessionGeneration && SharedPreferencesUtil().uid == owner;
    void retry() {
      if (!current()) return;
      _journalRetry?.cancel();
      _journalRetry = Timer(Duration(minutes: _journalDelayMinutes), () {
        if (!current()) return;
        if (_privateCloudSyncKnown) {
          unawaited(_resumePendantJournal(generation));
        } else {
          unawaited(_loadPrivateCloudSyncStatus(generation));
        }
      });
      _journalDelayMinutes = (_journalDelayMinutes * 2).clamp(1, 15);
    }

    try {
      bool allowed() => current() && _privateCloudSyncKnown && _privateCloudSyncEnabled;
      final journal = _pendantJournal;
      if (!await journal.hasReplayWork(owner) || !current()) return;
      if (allowed()) await journal.recover(owner, allowed);
      if (current() && await journal.hasReplayWork(owner)) retry();
    } catch (error) {
      Logger.debug('Pendant journal retry after ${error.runtimeType}');
      retry();
    }
  }

  int _singleLanguageModeRevision = 0;

  Future<void> _loadTranscriptionPreferences(int generation) async {
    final modeRevision = _singleLanguageModeRevision;
    try {
      final prefs = await _transcriptionPreferencesFetcher();
      if (generation != _sessionGeneration) return;
      if (prefs != null) {
        if (modeRevision == _singleLanguageModeRevision) {
          _singleLanguageMode = prefs['single_language_mode'] ?? false;
        }
        _transcriptionVocabulary = List<String>.from(prefs['vocabulary'] ?? []);
        _transcriptionVocabularyLoaded = true;
        _syncToCache();
        notifyListeners();
      }
    } catch (e) {
      if (generation != _sessionGeneration) return;
      Logger.error('Failed to load transcription preferences: $e');
      // Keep cached values on error, don't reset
    }
  }

  @visibleForTesting
  Future<void> loadTrainingDataOptIn() => _loadTrainingDataOptIn(_sessionGeneration);

  Future<void> _loadTrainingDataOptIn(int generation) async {
    try {
      final data = await _trainingDataFetcher();
      if (generation != _sessionGeneration) return;
      // A failed fetch returns null — keep the last known state instead of
      // showing the opt-in card again, which submits the user for review a
      // second time when they tap it.
      if (data != null) {
        _trainingDataOptedIn = data['opted_in'] ?? false;
        _trainingDataStatus = data['status'];
      }
    } catch (e) {
      if (generation != _sessionGeneration) return;
      Logger.error('Failed to load training data opt-in status: $e');
      // Keep the cached value on error, don't reset.
    }
  }

  Future<void> optInForTrainingData() async {
    final generation = _sessionGeneration;
    try {
      final success = await setTrainingDataOptIn();
      if (generation != _sessionGeneration) return;
      if (success) {
        _trainingDataOptedIn = true;
        _trainingDataStatus = 'pending_review';
        notifyListeners();
      }
    } catch (e, stackTrace) {
      Logger.error('Failed to opt-in for training data: $e\n$stackTrace');
      rethrow;
    }
  }

  /// Update local cached state without making an API call.
  /// Used when the backend has already set the value (e.g., after language change).
  void updateSingleLanguageModeLocally(bool value) {
    _singleLanguageModeRevision++;
    _singleLanguageMode = value;
    _syncToCache();
    notifyListeners();
  }

  Future<bool> setSingleLanguageMode(bool value) async {
    if (_isUpdatingSingleLanguageMode) return false;

    _isUpdatingSingleLanguageMode = true;
    notifyListeners();

    final generation = _sessionGeneration;
    try {
      final success = await setTranscriptionPreferences(
        singleLanguageMode: value,
      );
      if (generation != _sessionGeneration) return false;
      if (success) {
        _singleLanguageMode = value;
        _syncToCache();
      }
      return success;
    } catch (e, stackTrace) {
      Logger.error('Failed to set single language mode: $e\n$stackTrace');
      return false;
    } finally {
      if (generation == _sessionGeneration) {
        _isUpdatingSingleLanguageMode = false;
        notifyListeners();
      }
    }
  }

  Future<bool> updateTranscriptionVocabulary(List<String> vocabulary) async {
    if (_isUpdatingVocabulary) return false;

    _isUpdatingVocabulary = true;
    notifyListeners();

    final generation = _sessionGeneration;
    try {
      final success = await _vocabularySetter(vocabulary);
      if (generation != _sessionGeneration) return false;
      if (success) {
        _transcriptionVocabulary = vocabulary;
        _syncToCache();
      }
      return success;
    } catch (e, stackTrace) {
      Logger.error(
        'Failed to update transcription vocabulary: $e\n$stackTrace',
      );
      return false;
    } finally {
      if (generation == _sessionGeneration) {
        _isUpdatingVocabulary = false;
        notifyListeners();
      }
    }
  }

  /// A save replaces the whole list on the server, so an edit must start from
  /// the server's list rather than the cached copy left by a failed load. Loads
  /// it if needed; returns false, and nothing is saved, while it can't be read.
  Future<bool> _loadVocabularyBeforeEdit() async {
    if (_transcriptionVocabularyLoaded) return true;
    if (_isUpdatingVocabulary) return false;

    _isUpdatingVocabulary = true;
    notifyListeners();

    final generation = _sessionGeneration;
    try {
      await _loadTranscriptionPreferences(generation);
    } finally {
      if (generation == _sessionGeneration) {
        _isUpdatingVocabulary = false;
        notifyListeners();
      }
    }
    return generation == _sessionGeneration && _transcriptionVocabularyLoaded;
  }

  Future<bool> addVocabularyWords(List<String> words) async {
    if (words.isEmpty) return false;
    if (!await _loadVocabularyBeforeEdit()) return false;
    final seen = _transcriptionVocabulary.toSet();
    final newWords = <String>[];
    for (final raw in words) {
      final w = raw.trim();
      if (w.isEmpty) continue;
      if (!seen.add(w)) continue;
      newWords.add(w);
    }
    if (newWords.isEmpty) {
      return false;
    }
    final newVocabulary = [..._transcriptionVocabulary, ...newWords];
    return updateTranscriptionVocabulary(newVocabulary);
  }

  Future<bool> removeVocabularyWord(String word) async {
    if (!await _loadVocabularyBeforeEdit()) return false;
    final newVocabulary = _transcriptionVocabulary.where((w) => w != word).toList();
    return updateTranscriptionVocabulary(newVocabulary);
  }

  /// Bind a confirmation to the account that was visible when it opened.
  bool Function() capturePrivateCloudSyncOwner() {
    final generation = _sessionGeneration;
    final auth = _privateCloudSyncAuthority();
    final session = auth?.captureSessionSnapshot();
    return () =>
        generation == _sessionGeneration &&
        (auth == null || (session != null && auth.isSessionSnapshotCurrent(session)));
  }

  Future<bool> setPrivateCloudSync(
    bool value, {
    bool Function()? ownerIsCurrent,
  }) async {
    final generation = _sessionGeneration;
    final owner = SharedPreferencesUtil().uid;
    final session = SharedPreferencesUtil().accountSession;
    final ownerCurrent = ownerIsCurrent ?? capturePrivateCloudSyncOwner();
    bool current() => session == SharedPreferencesUtil().accountSession && ownerCurrent();
    if (_privateCloudSyncSaving || !current()) return false;
    _privateCloudSyncSaving = true;
    notifyListeners();
    try {
      if (!current()) return false;
      var enabled = value;
      Object? failure;
      try {
        final success = await _privateCloudSyncSetter(value, canSend: current);
        if (!success)
          failure = Exception(
            'Server did not confirm private cloud sync update',
          );
      } catch (e) {
        failure = e;
      }
      if (!current()) return false;
      // Reads that started earlier may have captured the setting before the write.
      var revision = ++_privateCloudSyncRevision;
      if (failure != null) {
        // The server can save the change and still fail to answer. Show what it has now.
        final saved = await _privateCloudSyncFetcher().timeout(const Duration(seconds: 10)).catchError((_) => null);
        if (!current()) return false;
        if (_privateCloudSyncApplied > revision) {
          // The page was opened during this read and asked later.
          revision = _privateCloudSyncApplied;
          enabled = _privateCloudSyncEnabled;
        } else {
          if (saved == null) throw failure;
          enabled = saved;
        }
      }
      _privateCloudSyncApplied = revision;
      _privateCloudSyncEnabled = enabled;
      SyncUploadGate.confirmAccountSync(owner, enabled);
      _privateCloudSyncKnown = true;
      if (enabled) {
        unawaited(_resumePendantJournal(generation));
      } else {
        _journalRetry?.cancel();
      }
      if (enabled != value) throw failure!;
      return true;
    } catch (e, stackTrace) {
      if (!current()) return false;
      Logger.error('Failed to set private cloud sync: $e\n$stackTrace');
      rethrow;
    } finally {
      if (generation == _sessionGeneration) {
        _privateCloudSyncSaving = false;
        notifyListeners();
      }
    }
  }

  Future<void> updateUserGeolocationIfNeeded(Map<String, dynamic> data) async {
    try {
      final newLocation = Geolocation(
        latitude: data['latitude'],
        longitude: data['longitude'],
        accuracy: data['accuracy'],
        altitude: data['altitude'],
        time: DateTime.parse(data['time']).toUtc(),
      );

      // Ensure new location has valid coordinates before proceeding.
      if (newLocation.latitude == null || newLocation.longitude == null) {
        Logger.log('Received location update with null coordinates, skipping.');
        return;
      }

      if (_lastKnownLocation != null && _lastKnownLocation!.latitude != null && _lastKnownLocation!.longitude != null) {
        // Truncate to 4 decimal places for comparison
        final lastLat = double.parse(
          _lastKnownLocation!.latitude!.toStringAsFixed(4),
        );
        final lastLon = double.parse(
          _lastKnownLocation!.longitude!.toStringAsFixed(4),
        );
        final newLat = double.parse(newLocation.latitude!.toStringAsFixed(4));
        final newLon = double.parse(newLocation.longitude!.toStringAsFixed(4));

        // Only update if location has changed up to 4 decimal places
        if (lastLat == newLat && lastLon == newLon) {
          Logger.log(
            'User has not moved significantly (based on 4 decimal places), skipping geolocation update.',
          );
          return;
        }
      }

      Logger.log('Updating user geolocation.');
      await updateUserGeolocation(geolocation: newLocation);
      _lastKnownLocation = newLocation;
    } catch (e, stackTrace) {
      Logger.error('Failed to update user geolocation: $e\n$stackTrace');
    }
  }

  Future<int> getMigrationCountFor(String targetLevel) async {
    if (dataProtectionLevel == targetLevel) return 0;
    try {
      final objects = await PrivacyApi.checkMigration(targetLevel);
      return objects.length;
    } catch (e) {
      return 0;
    }
  }

  Future<void> updateDataProtectionLevel(String targetLevel) async {
    final generation = _sessionGeneration;
    if (_isMigrating) return;

    final ctx = globalNavigatorKey.currentContext;
    _isMigrating = true;
    _migrationFailed = false;
    _sourceLevel = _dataProtectionLevel;
    _targetLevel = targetLevel;
    _startTime = DateTime.now();
    _migrationMessage = ctx?.l10n.analyzingYourData ?? 'Analyzing your data...';
    notifyListeners();

    try {
      await PrivacyApi.startMigration(targetLevel);
      if (generation != _sessionGeneration) return;

      final l10n = ctx?.l10n;
      NotificationService.instance.showNotification(
        id: _migrationNotificationId,
        title: ctx?.l10n.omiSays ?? 'omi says',
        body: l10n == null
            ? 'Migrating to $targetLevel protection...'
            : l10n.migratingToProtection(
                dataProtectionLevelLabel(l10n, targetLevel),
              ),
        layout: NotificationLayout.Default,
        payload: {'navigate_to': '/settings/data-privacy'},
      );

      _migrationQueue = await PrivacyApi.checkMigration(targetLevel);
      if (generation != _sessionGeneration) return;
      _processedCount = 0;

      if (_migrationQueue.isEmpty) {
        _migrationMessage = ctx?.l10n.noDataToMigrateFinalizing ?? 'No data to migrate. Finalizing...';
        notifyListeners();
        await _finalize(targetLevel);
        return;
      }

      const batchSize = 100;
      for (var i = 0; i < _migrationQueue.length; i += batchSize) {
        final end = (i + batchSize > _migrationQueue.length) ? _migrationQueue.length : i + batchSize;
        final batch = _migrationQueue.sublist(i, end);
        final itemType = _getMigrationItemName(batch.first.type);

        await PrivacyApi.migrateObjectsBatch(batch);
        if (generation != _sessionGeneration) return;

        _processedCount += batch.length;
        final percentage = ((_processedCount / migrationTotalCount) * 100).toInt();
        _migrationMessage =
            ctx?.l10n.migratingItemsProgress(itemType, percentage) ?? 'Migrating $itemType... $percentage%';

        notifyListeners();
      }

      _migrationMessage = ctx?.l10n.allObjectsMigratedFinalizing ?? 'All objects migrated. Finalizing...';
      notifyListeners();
      await _finalize(targetLevel);
    } catch (e, stackTrace) {
      if (generation != _sessionGeneration) return;
      Logger.error('Failed to update data protection level: $e\n$stackTrace');
      _isMigrating = false;
      _migrationFailed = true;
      _migrationMessage = ctx?.l10n.migrationErrorOccurred ?? 'An error occurred during migration. Please try again.';

      NotificationService.instance.showNotification(
        id: _migrationNotificationId,
        title: ctx?.l10n.omiSays ?? 'omi says',
        body: ctx?.l10n.migrationErrorOccurred ?? 'An error occurred during data migration. Please try again.',
        layout: NotificationLayout.Default,
        payload: {'navigate_to': '/settings/data-privacy'},
      );

      notifyListeners();
      rethrow;
    }
  }

  Future<void> _finalize(String targetLevel) async {
    final ctx = globalNavigatorKey.currentContext;
    final generation = _sessionGeneration;
    await PrivacyApi.finalizeMigration(targetLevel);
    if (generation != _sessionGeneration) return;
    _dataProtectionLevel = targetLevel;
    _isMigrating = false;
    _migrationFailed = false;
    _migrationMessage = ctx?.l10n.migrationComplete ?? 'Migration complete!';
    _startTime = null;
    _processedCount = 0;
    _migrationQueue = [];

    final l10n = ctx?.l10n;
    NotificationService.instance.showNotification(
      id: _migrationNotificationId,
      title: ctx?.l10n.omiSays ?? 'omi says',
      body: l10n == null
          ? 'Your data is now protected with the new $targetLevel settings.'
          : l10n.dataProtectedWithSettings(
              dataProtectionLevelLabel(l10n, targetLevel),
            ),
      layout: NotificationLayout.Default,
      payload: {'navigate_to': '/settings/data-privacy'},
    );
    // Clear the notification after a few seconds
    Future.delayed(const Duration(seconds: 5), () {
      NotificationService.instance.clearNotification(_migrationNotificationId);
    });

    notifyListeners();
  }
}
