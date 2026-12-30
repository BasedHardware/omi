import 'dart:async';

import 'package:flutter/material.dart';
import 'package:omi/services/integrations/connection_read.dart';

import 'package:omi/backend/http/api/task_integrations.dart';
import 'package:omi/pages/settings/connection_row.dart';
import 'package:omi/pages/settings/task_integrations_page.dart';
import 'package:omi/services/integrations/apple_reminders_service.dart';
import 'package:omi/services/integrations/asana_service.dart';
import 'package:omi/services/integrations/clickup_service.dart';
import 'package:omi/services/integrations/google_tasks_service.dart';
import 'package:omi/services/integrations/todoist_service.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/platform/platform_service.dart';

class TaskIntegrationProvider extends ChangeNotifier {
  final Future<bool> Function(String appKey) _setDefaultTaskIntegration;
  final Future<TaskIntegrationsResponse?> Function() _fetchStatus;
  final Future<bool> Function(String appKey, Map<String, dynamic> details) _saveDetails;
  final bool _supportsAppleReminders;
  final Future<bool> Function() _readApplePermission;
  final Duration statusTimeout;
  Future<void>? _inFlightLoad;
  int _readGeneration = 0;
  final _activeReads = <ConnectionRead<Object?>>{};
  bool _hasLoadError = false;
  bool _hasConfirmedDefault = false;
  TaskIntegrationApp _selectedApp;
  Map<String, dynamic> _connectionDetails = {};
  bool _isLoading = false;
  bool _hasLoaded = false;
  bool _appleRemindersPermission = false;
  bool _appleRemindersPermissionManuallySet = false;
  int _sessionGeneration = 0;

  TaskIntegrationProvider({
    Future<bool> Function(String appKey)? setDefaultTaskIntegrationFn,
    Future<TaskIntegrationsResponse?> Function()? fetchStatus,
    Future<bool> Function(String appKey, Map<String, dynamic> details)? saveDetails,
    bool? supportsAppleReminders,
    Future<bool> Function()? readApplePermission,
    this.statusTimeout = const Duration(seconds: 45),
  })  : _setDefaultTaskIntegration = setDefaultTaskIntegrationFn ?? setDefaultTaskIntegration,
        _fetchStatus = fetchStatus ?? getTaskIntegrations,
        _saveDetails = saveDetails ?? saveTaskIntegration,
        _supportsAppleReminders = supportsAppleReminders ?? PlatformService.isApple,
        _readApplePermission = readApplePermission ?? (() => AppleRemindersService().hasPermission()),
        _selectedApp = (supportsAppleReminders ?? PlatformService.isApple)
            ? TaskIntegrationApp.appleReminders
            : TaskIntegrationApp.googleTasks;

  TaskIntegrationApp get selectedApp => _selectedApp;
  Map<String, dynamic> get connectionDetails => _connectionDetails;
  bool get isLoading => _isLoading;
  bool get hasLoaded => _hasLoaded;
  bool get hasLoadError => _hasLoadError;

  /// Load default app and connection details from backend
  Future<void> loadFromBackend({bool forceRefresh = false, bool silent = false, bool refreshApplePermission = true}) {
    final existing = _inFlightLoad;
    if (existing != null && !forceRefresh) return existing;
    late final Future<void> started;
    started = _loadFromBackendBody(++_readGeneration, silent: silent, refreshApplePermission: refreshApplePermission)
        .whenComplete(() {
      if (identical(_inFlightLoad, started)) _inFlightLoad = null;
    });
    _inFlightLoad = started;
    return started;
  }

  Future<void> _loadFromBackendBody(int readGeneration,
      {required bool silent, required bool refreshApplePermission}) async {
    final generation = _sessionGeneration;
    bool isCurrent() => generation == _sessionGeneration && readGeneration == _readGeneration;
    if (!silent) {
      _isLoading = true;
      notifyListeners();
    }

    try {
      final read = ConnectionRead(_fetchStatus, statusTimeout);
      _activeReads.add(read);
      TaskIntegrationsResponse? response;
      try {
        response = await read.future;
      } finally {
        _activeReads.remove(read);
      }
      if (!isCurrent()) return;
      if (response == null) {
        _hasLoadError = true;
        return;
      }
      // Validate the entire status snapshot before mutating cached grants.
      for (final key in ['todoist', 'asana', 'google_tasks', 'clickup']) {
        final value = response.integrations[key];
        if (value != null && (value is! Map<String, dynamic> || value['connected'] is! bool)) {
          _hasLoadError = true;
          return;
        }
      }
      _hasLoadError = false;
      _connectionDetails = Map<String, dynamic>.from(response.integrations);

      // The server status DTO deliberately omits provider secrets. Its connected
      // verdict is authoritative; do not require a token on the client.
      TodoistService().setAuthenticated(
        _connectionDetails['todoist']?['connected'] == true,
      );
      AsanaService().setAuthenticated(
        _connectionDetails['asana']?['connected'] == true,
      );
      GoogleTasksService().setAuthenticated(
        _connectionDetails['google_tasks']?['connected'] == true,
      );
      ClickUpService().setAuthenticated(
        _connectionDetails['clickup']?['connected'] == true,
      );

      // Resolving a cloud export needs the server's saved destination, not
      // EventKit. Apple exports still require a fresh native permission check;
      // ordinary Settings loads continue refreshing all connected apps.
      if (_supportsAppleReminders &&
          !_appleRemindersPermissionManuallySet &&
          (refreshApplePermission || response.defaultApp == 'apple_reminders')) {
        final permission = await _readApplePermission();
        if (!isCurrent()) return;
        _appleRemindersPermission = permission;
        // Ensure backend has connected status for Apple Reminders if permission is granted
        if (_appleRemindersPermission && _connectionDetails['apple_reminders']?['connected'] != true) {
          await saveConnectionDetails('apple_reminders', {'connected': true});
          if (!isCurrent()) return;
        }
      }
      _appleRemindersPermissionManuallySet = false;

      final defaultApp = response.defaultApp;
      _hasConfirmedDefault = TaskIntegrationApp.values.any((app) => app.key == defaultApp);
      if (defaultApp != null && defaultApp.isNotEmpty) {
        _selectedApp = TaskIntegrationApp.values.firstWhere(
          (app) => app.key == defaultApp,
          orElse: () => _supportsAppleReminders ? TaskIntegrationApp.appleReminders : TaskIntegrationApp.googleTasks,
        );
      }
    } catch (e) {
      if (!isCurrent()) return;
      _hasLoadError = true;
      Logger.debug('Error loading task integration statuses');
    } finally {
      if (isCurrent()) {
        _isLoading = false;
        _hasLoaded = true;
        notifyListeners();
      }
    }
  }

  /// Default writes run one at a time in the order they were chosen, so the
  /// server ends on the user's latest choice; only that choice publishes.
  Future<void> _defaultWrites = Future.value();
  int _defaultChoice = 0;

  /// Numbers every choice when the person makes it. [_defaultChoice] is the newest one that reached
  /// [setSelectedApp], so a choice whose own save was slow can tell that it was overtaken.
  int _choices = 0;

  /// The app whose list is saved while making it the default failed. Cleared once any default is
  /// chosen, so a later save tries again instead of leaving it connected with no tasks sent.
  TaskIntegrationApp? _owedDefault;
  int _owedChoice = 0;
  bool owesDefault(TaskIntegrationApp app) => _owedDefault == app;

  /// Set default app and save to backend.
  ///
  /// Only publishes the selection after the server accepts it so local state
  /// cannot claim a default that was never persisted. A save made while an
  /// earlier one is in flight waits for it; a choice replaced before it is sent
  /// is skipped, and a replaced choice never publishes. [choice] is the number of a choice made
  /// earlier; without one, this is a new choice.
  Future<bool> setSelectedApp(TaskIntegrationApp app, {int? choice}) async {
    final generation = _sessionGeneration;
    choice ??= ++_choices;
    if (choice < _defaultChoice) return false;
    _defaultChoice = choice;
    if (_owedDefault != app) _owedDefault = null;
    final previous = _defaultWrites;
    final written = Completer<void>();
    _defaultWrites = written.future;
    try {
      await previous;
      if (generation != _sessionGeneration || choice != _defaultChoice) return false;
      final read = ConnectionRead(() => _setDefaultTaskIntegration(app.key), statusTimeout);
      _activeReads.add(read);
      bool success;
      try {
        success = await read.future;
      } finally {
        _activeReads.remove(read);
      }
      if (generation != _sessionGeneration || choice != _defaultChoice || !success) return false;

      // A status read issued before this write cannot restore the prior default.
      _readGeneration++;
      _inFlightLoad = null;
      _isLoading = false;
      _selectedApp = app;
      _owedDefault = null;
      _hasConfirmedDefault = true;
      notifyListeners();
      return true;
    } catch (e) {
      Logger.debug('Error saving default task integration: $e');
      return false;
    } finally {
      written.complete();
    }
  }

  /// Resolve the saved choice before a bulk export. A platform default or the
  /// first connected app is presentation state, never export authorization.
  Future<TaskIntegrationApp?> resolveExportTarget() async {
    final generation = _sessionGeneration;
    final writes = _defaultWrites;
    await writes;
    if (generation != _sessionGeneration || !identical(writes, _defaultWrites)) return null;
    final choice = _defaultChoice;
    final loading = loadFromBackend(forceRefresh: true, silent: true, refreshApplePermission: false);
    final readGeneration = _readGeneration;
    // Native permission/status repair is also asynchronous. A stalled refresh
    // must release the Export button without authorizing a cached destination.
    final read = ConnectionRead<Object?>(() async {
      await loading;
      return null;
    }, statusTimeout);
    _activeReads.add(read);
    try {
      await read.future;
    } catch (_) {
      if (generation == _sessionGeneration && readGeneration == _readGeneration) {
        _hasLoadError = true;
      }
      return null;
    } finally {
      _activeReads.remove(read);
    }
    if (generation != _sessionGeneration ||
        choice != _defaultChoice ||
        readGeneration != _readGeneration ||
        _hasLoadError ||
        !_hasConfirmedDefault) {
      return null;
    }
    return isAppConnected(_selectedApp) ? _selectedApp : null;
  }

  /// Save connection details to backend
  Future<bool> saveConnectionDetails(String appKey, Map<String, dynamic> details) async {
    final generation = _sessionGeneration;
    try {
      final success = await _saveDetails(appKey, details);
      if (generation != _sessionGeneration) return false;
      if (success) {
        _connectionDetails[appKey] = details;
        notifyListeners();
        return true;
      }
      return false;
    } catch (e) {
      Logger.debug('Error saving connection details: $e');
      return false;
    }
  }

  /// Saves where an app's tasks go; true once the server has it. The first choice finishes
  /// connecting the app, so it also becomes the default, unless a newer choice was made meanwhile:
  /// [owesDefault] says when that part failed.
  ///
  /// Sends [destination] alone. The rest of the remembered status, `connected` above all, is the
  /// server's: sending it back would reconnect an app that was removed since.
  Future<bool> saveDestination(TaskIntegrationApp app, Map<String, dynamic> destination) async {
    final generation = _sessionGeneration;
    final finishing = statusOf(app) != ConnectionStatus.connected || owesDefault(app);
    final choice = ++_choices;
    try {
      if (!await _saveDetails(app.key, destination) || generation != _sessionGeneration) return false;
    } catch (e) {
      Logger.debug('Error saving the destination: ${e.runtimeType}');
      return false;
    }
    final details = _connectionDetails[app.key];
    if (details is! Map) return true; // Removed while this was on its way.
    _connectionDetails[app.key] = {...details.cast<String, dynamic>(), ...destination};
    notifyListeners();
    if (finishing && choice >= _defaultChoice) {
      _owedDefault = app;
      _owedChoice = choice;
      await setSelectedApp(app, choice: choice);
    }
    return true;
  }

  /// Tries again to make [app] the default, as the choice it was. False when it is not the default
  /// after this; nothing is sent when a newer choice has replaced it or the app was removed.
  Future<bool> retryDefault(TaskIntegrationApp app) async {
    if (!owesDefault(app)) return false;
    if (_connectionDetails[app.key] == null) {
      _owedDefault = null;
      return false;
    }
    return setSelectedApp(app, choice: _owedChoice);
  }

  /// Delete connection details from backend
  Future<bool> deleteConnection(String appKey) async {
    final generation = _sessionGeneration;
    try {
      final success = await deleteTaskIntegration(appKey);
      if (generation != _sessionGeneration) return false;
      if (success) {
        _connectionDetails.remove(appKey);
        if (_owedDefault?.key == appKey) _owedDefault = null;
        notifyListeners();
        return true;
      }
      return false;
    } catch (e) {
      Logger.debug('Error deleting connection: $e');
      return false;
    }
  }

  /// Whether tasks can reach [app] right now. The server keeps an app it can no longer sign in to
  /// as `connected: false`; one that was never connected has no entry.
  ConnectionStatus statusOf(TaskIntegrationApp app) {
    final details = _connectionDetails[app.key];
    if (app == TaskIntegrationApp.appleReminders && _appleRemindersPermission) return ConnectionStatus.connected;
    if (details is! Map) return ConnectionStatus.notConnected;
    if (app == TaskIntegrationApp.appleReminders) {
      return details['connected'] == true ? ConnectionStatus.reconnect : ConnectionStatus.notConnected;
    }
    if (details['connected'] != true) return ConnectionStatus.reconnect;
    // An older server leaves these ids out; only an explicit null says nothing is chosen.
    bool unset(String id) => details.containsKey(id) && details[id] == null;
    return switch (app) {
      TaskIntegrationApp.asana when unset('workspace_gid') => ConnectionStatus.chooseList,
      TaskIntegrationApp.clickup when unset('list_id') => ConnectionStatus.chooseList,
      // Signing in is what picks the Google Tasks list.
      TaskIntegrationApp.googleTasks when unset('default_list_id') => ConnectionStatus.reconnect,
      _ => ConnectionStatus.connected,
    };
  }

  bool isAppConnected(TaskIntegrationApp app) => statusOf(app) == ConnectionStatus.connected;

  /// Whether the server says where [app]'s tasks go. An older server never does, so a fresh
  /// sign-in still asks for the place there.
  bool namesDestination(TaskIntegrationApp app) {
    final details = _connectionDetails[app.key];
    if (details is! Map) return false;
    return switch (app) {
      TaskIntegrationApp.asana => details['workspace_gid'] != null,
      TaskIntegrationApp.clickup => details['list_id'] != null,
      _ => true,
    };
  }

  Future<void> updateAppleRemindersPermission({bool? granted}) async {
    final generation = _sessionGeneration;
    if (_supportsAppleReminders) {
      if (granted != null) {
        _appleRemindersPermission = granted;
        _appleRemindersPermissionManuallySet = true;
      } else {
        _appleRemindersPermission = await AppleRemindersService().hasPermission();
        if (generation != _sessionGeneration) return;
      }
      if (generation != _sessionGeneration) return;
      notifyListeners();
    }
  }

  /// Get connection details for a specific app
  Map<String, dynamic>? getConnectionDetails(String appKey) {
    return _connectionDetails[appKey];
  }

  /// Trigger a refresh (called after OAuth completes)
  Future<void> refresh() => loadFromBackend(forceRefresh: true);

  void clearUserData() {
    _sessionGeneration++;
    _readGeneration++;
    for (final read in _activeReads) {
      read.cancel();
    }
    _activeReads.clear();
    _inFlightLoad = null;
    _hasLoadError = false;
    _selectedApp = _supportsAppleReminders ? TaskIntegrationApp.appleReminders : TaskIntegrationApp.googleTasks;
    _hasConfirmedDefault = false;
    _owedDefault = null;
    _connectionDetails = {};
    _isLoading = false;
    _hasLoaded = false;
    _appleRemindersPermission = false;
    _appleRemindersPermissionManuallySet = false;
    TodoistService().setAuthenticated(false);
    AsanaService().setAuthenticated(false);
    GoogleTasksService().setAuthenticated(false);
    ClickUpService().setAuthenticated(false);
    notifyListeners();
  }

  @override
  void dispose() {
    _sessionGeneration++;
    _readGeneration++;
    for (final read in _activeReads) {
      read.cancel();
    }
    _activeReads.clear();
    super.dispose();
  }
}
