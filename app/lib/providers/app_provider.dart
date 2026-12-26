import 'dart:async';

import 'package:flutter/foundation.dart' show visibleForTesting;
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:collection/collection.dart';

import 'package:omi/backend/http/api/apps.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/app.dart';
import 'package:omi/app_globals.dart';
import 'package:omi/providers/base_provider.dart';
import 'package:omi/utils/alerts/app_dialog.dart';
import 'package:omi/utils/alerts/app_snackbar.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';

/// The shape of the apps-search request, named once so the test seam can refer to it.
typedef AppsSearchRequest = Future<({List<App> apps, Map<String, dynamic> pagination, Map<String, dynamic>? filters})>
    Function({
  String? query,
  String? category,
  double? minRating,
  String? capability,
  String? sort,
  bool? myApps,
  bool? installedApps,
  int offset,
  int limit,
});

class AppProvider extends BaseProvider {
  /// Test seam — overrides [retrieveAppsSearch] in [performServerSearch].
  @visibleForTesting
  AppsSearchRequest? searchAppsOverride;

  @visibleForTesting
  Future<Map<String, dynamic>?> Function(String)? appDetailsOverride;

  /// Test seam — overrides [enableAppServer] in [toggleApp].
  @visibleForTesting
  Future<(bool, String)> Function(String appId)? enableAppOverride;

  /// Test seam — overrides [disableAppServer] in [toggleApp].
  @visibleForTesting
  Future<bool> Function(String appId)? disableAppOverride;

  @visibleForTesting
  Future<List<Map<String, dynamic>>> Function()? retrieveAppsGroupedOverride;

  @visibleForTesting
  Future<List<String>> Function()? getEnabledAppsOverride;

  @visibleForTesting
  Future<List<App>> Function()? retrievePopularAppsOverride;

  List<App> apps = [];
  List<App>? _cachedApps;
  int? _cachedAppsRevision;

  // Decode persisted models once per catalog/account revision. Keep this
  // snapshot separate from the server search/grouped catalog.
  List<App> get _appsFromCache {
    final prefs = SharedPreferencesUtil();
    if (_cachedApps == null || _cachedAppsRevision != prefs.appsListRevision) {
      _cachedApps = prefs.appsList;
      _cachedAppsRevision = prefs.appsListRevision;
    }
    return _cachedApps!;
  }

  List<App> popularApps = [];
  // v2 grouped apps: [{ category: {id,title}, data: List<App>, pagination: {...} }]
  List<Map<String, dynamic>> groupedApps = [];

  bool filterChat = true;
  bool filterMemories = true;
  bool filterExternal = true;
  String searchQuery = '';
  bool installedAppsOptionSelected = true;

  List<bool> appLoading = [];

  String selectedChatAppId = "";

  bool isAppOwner = false;
  bool appPublicToggled = false;

  bool isLoading = false;
  bool isSearching = false;

  // Share an in-flight load with callers that arrive while the Apps tab is
  // being initialized. This prevents a rebuild or deep link from starting a
  // second catalog request while preserving explicit later refreshes.
  Future<void>? _appsLoad;
  Future<void>? _popularAppsLoad;
  int _activeCatalogLoads = 0;

  /// Changes when the signed-in account does; answers asked for under an older value are dropped.
  int _accountEpoch = 0;

  List<Category> categories = [];
  List<AppCapability> capabilities = [];
  Map<String, dynamic> filters = {};
  List<App> filteredApps = [];
  List<App> searchResults = [];

  List<App> get userPrivateApps => apps.where((app) => app.private).toList();

  List<App> get userPublicApps =>
      apps.where((app) => (!app.private && app.uid == SharedPreferencesUtil().uid)).toList();

  Future<App?> getAppFromId(String id) async {
    if (apps.isEmpty) {
      apps = List<App>.of(_appsFromCache);
    }
    var app = apps.firstWhereOrNull((app) => app.id == id);
    if (app == null) {
      final account = _accountEpoch;
      final uid = SharedPreferencesUtil().uid;
      var appRes = await (appDetailsOverride ?? getAppDetailsServer)(id);
      if (account != _accountEpoch || uid != SharedPreferencesUtil().uid) return null;
      if (appRes != null) {
        app = App.fromJson(appRes);
      }
      return app;
    }
    return app;
  }

  Future<App?> getAppDetails(String id) async {
    final account = _accountEpoch;
    final uid = SharedPreferencesUtil().uid;
    final data = await (appDetailsOverride ?? getAppDetailsServer)(id);
    if (data == null || account != _accountEpoch || uid != SharedPreferencesUtil().uid) return null;
    final fresh = App.fromJson(data);
    if (fresh.id != id) return null;
    final index = apps.indexWhere((app) => app.id == id);
    if (index >= 0) {
      apps[index] = fresh;
      notifyListeners();
    }
    return fresh;
  }

  void updateInstalledAppsOptionSelected(bool value) {
    installedAppsOptionSelected = value;
    notifyListeners();
  }

  void addOrRemoveFilter(String filter, String filterGroup) {
    bool isAdding = !filters.containsKey(filterGroup) || filters[filterGroup] != filter;

    if (filters.containsKey(filterGroup)) {
      if (filters[filterGroup] == filter) {
        filters.remove(filterGroup);
      } else {
        filters[filterGroup] = filter;
      }
    } else {
      filters.addAll({filterGroup: filter});
    }

    // Track filter changes
    if (filterGroup == 'Apps') {
      if (filter == 'My Apps') {
        PlatformManager.instance.analytics.appsFilterMyApps(enabled: isAdding);
      } else if (filter == 'Installed Apps') {
        PlatformManager.instance.analytics.appsFilterInstalled(enabled: isAdding);
      }
    } else if (filterGroup == 'Rating') {
      if (isAdding) {
        String ratingStr = filter.replaceAll('+ Stars', '').trim();
        int? rating = int.tryParse(ratingStr);
        if (rating != null) {
          PlatformManager.instance.analytics.appsFilterRating(rating: rating);
        }
      }
    } else if (filterGroup == 'Sort' && isAdding) {
      PlatformManager.instance.analytics.appsSortChanged(sortOption: filter);
    }

    notifyListeners();
  }

  void addOrRemoveCategoryFilter(Category category) {
    bool isAdding = !filters.containsKey('Category') || filters['Category'] != category;

    if (filters.containsKey('Category')) {
      if (filters['Category'] == category) {
        filters.remove('Category');
      } else {
        filters['Category'] = category;
      }
    } else {
      filters.addAll({'Category': category});
    }

    // Track category filter
    if (isAdding) {
      PlatformManager.instance.analytics.appsFilterCategory(category: category.title);
    }

    notifyListeners();
  }

  void addOrRemoveCapabilityFilter(AppCapability capability) {
    bool isAdding = !filters.containsKey('Capabilities') || filters['Capabilities'] != capability;

    if (filters.containsKey('Capabilities')) {
      if (filters['Capabilities'] == capability) {
        filters.remove('Capabilities');
      } else {
        filters['Capabilities'] = capability;
      }
    } else {
      filters.addAll({'Capabilities': capability});
    }

    // Track capability filter
    if (isAdding) {
      PlatformManager.instance.analytics.appsFilterCapability(capability: capability.title);
    }

    notifyListeners();
  }

  bool isFilterSelected(String filter, String filterGroup) {
    return filters.containsKey(filterGroup) && filters[filterGroup] == filter;
  }

  bool isCategoryFilterSelected(Category category) {
    return filters.containsKey('Category') && filters['Category'] == category;
  }

  bool isCapabilityFilterSelected(AppCapability capability) {
    return filters.containsKey('Capabilities') && filters['Capabilities'] == capability;
  }

  void clearFilters() {
    filters.clear();
    filterApps();
    notifyListeners();
  }

  void clearUserData() {
    _accountEpoch++;
    // Loads and refreshes belong to that account: the next one starts its own.
    _appsLoad = null;
    _popularAppsLoad = null;
    _activeCatalogLoads = 0;
    isLoading = false;
    appLoading = [];
    _refreshTimer?.cancel();
    _latestSearchRevision++;
    searchQuery = '';
    selectedChatAppId = '';
    pendingDisables.clear();
    _cachedApps = null;
    _cachedAppsRevision = null;
    _prefsUpdateTimer?.cancel();
    apps = [];
    popularApps = [];
    groupedApps = [];
    searchResults = [];
    filteredApps = [];
    filters = {};
    notifyListeners();
  }

  void removeFilter(String filterGroup) {
    filters.remove(filterGroup);
    filterApps();
    notifyListeners();
  }

  bool isFilterActive() {
    return filters.isNotEmpty;
  }

  bool isSearchActive() {
    return searchQuery.isNotEmpty;
  }

  void searchApps(String query) {
    searchQuery = query.trim().isEmpty ? '' : query;
    unawaited(applyFilters());
  }

  bool _hasServerSideFilters() {
    return filters.containsKey('Category') ||
        filters.containsKey('Rating') ||
        filters.containsKey('Capabilities') ||
        filters.containsKey('Apps');
  }

  /// Identifies the newest search the user has asked for.
  ///
  /// A revision rather than the query text, because the text is not what makes a
  /// search unique: narrowing by category while the same word is still loading
  /// changes the results completely and changes the text not at all. Anything
  /// keyed on the text alone cannot tell those two requests apart, and answers
  /// the second with the first one's unfiltered results.
  int _latestSearchRevision = 0;

  bool _isDrainingSearchQueue = false;

  Future<void> performServerSearch() async {
    // Every call is a fresh statement of what the user wants, whether the text or
    // the filters moved.
    final revision = ++_latestSearchRevision;

    // A run already under way will pick this revision up when its current request
    // returns. Starting a second one would race it for the results.
    if (_isDrainingSearchQueue) {
      return;
    }

    _isDrainingSearchQueue = true;
    isSearching = true;
    notifyListeners();

    try {
      // Drain the queue inside one run rather than ending and restarting per
      // request. Ending in between would publish "not searching" with the results
      // of a search the user has already moved past — which the apps screen
      // renders as "No apps found" for a search that is still outstanding.
      var revisionBeingSearched = revision;
      while (true) {
        await _runOneSearch(revisionBeingSearched);
        if (_latestSearchRevision == revisionBeingSearched) {
          break;
        }
        revisionBeingSearched = _latestSearchRevision;
      }
    } finally {
      _isDrainingSearchQueue = false;
      isSearching = false;
      notifyListeners();
    }
  }

  /// Runs one search request and publishes it only if it is still the current one.
  Future<void> _runOneSearch(int revisionBeingSearched) async {
    // Read the query and filters this request is for before awaiting, so a change
    // made while it is in flight cannot be mistaken for what it asked the server.
    final queryBeingSearched = searchQuery.toLowerCase();

    // Nothing to ask the server: an empty box with no filter narrowing it. Reached
    // when clearing the box supersedes a request that was already in flight;
    // searchApps has cleared the results for that case already.
    if (queryBeingSearched.trim().isEmpty && !_hasServerSideFilters()) {
      return;
    }

    try {
      final result = await (searchAppsOverride ?? retrieveAppsSearch)(
        query: queryBeingSearched.isEmpty ? null : queryBeingSearched,
        category: _selectedCategoryId(),
        minRating: _selectedMinRating(),
        capability: _selectedCapabilityId(),
        myApps: _isAppsFilter('My Apps'),
        installedApps: _isAppsFilter('Installed Apps'),
        offset: 0,
        limit: 100,
      );

      // The user changed the search while this was in flight; these results are stale.
      if (revisionBeingSearched != _latestSearchRevision) {
        return;
      }

      searchResults = List.of(result.apps);
      final comparator = _getSortComparator();
      if (comparator != null) searchResults.sort(comparator);
      filteredApps = searchResults;

      // Track search if there was a query
      if (queryBeingSearched.isNotEmpty) {
        PlatformManager.instance.analytics.appsSearched(
          searchTerm: queryBeingSearched,
          resultCount: result.apps.length,
        );
      }
    } catch (e) {
      filterApps();
    }
  }

  String? _selectedCategoryId() {
    final category = filters['Category'];
    return category is Category ? category.id : null;
  }

  double? _selectedMinRating() {
    final rating = filters['Rating'];
    return rating is String ? double.tryParse(rating.replaceAll('+ Stars', '')) : null;
  }

  String? _selectedCapabilityId() {
    final capability = filters['Capabilities'];
    return capability is AppCapability ? capability.id : null;
  }

  /// True only when the Apps filter is set to [value], matching the server's
  /// mutually exclusive `my_apps` / `installed_apps` flags.
  bool? _isAppsFilter(String value) => filters['Apps'] == value ? true : null;

  Future<void> applyFilters() async {
    if (isSearchActive() || _hasServerSideFilters()) {
      await performServerSearch();
    } else {
      // Reset can supersede an in-flight server filter just like clearing the search field.
      _latestSearchRevision++;
      searchResults = [];
      isSearching = false;
      filterApps();
      notifyListeners();
    }
  }

  void filterApps() {
    if (_hasServerSideFilters() && searchResults.isNotEmpty) {
      filteredApps = searchResults;
      return;
    }

    if (apps.isEmpty && searchResults.isEmpty) {
      filteredApps = [];
      return;
    }

    if (apps.isEmpty && searchResults.isNotEmpty) {
      filteredApps = searchResults;
      return;
    }

    final currentUid = SharedPreferencesUtil().uid;
    final lowercaseQuery = searchQuery.toLowerCase();

    List<App> result = apps.where((app) {
      bool passesFilters = true;

      for (final entry in filters.entries) {
        final key = entry.key;
        final value = entry.value;

        switch (key) {
          case 'Apps':
            if (value == 'Installed Apps') {
              if (!app.enabled) passesFilters = false;
            } else if (value == 'My Apps') {
              if (!app.isOwner(currentUid)) passesFilters = false;
            }
            break;
          case 'Category':
            if (value is Category) {
              if (app.category != value.id) passesFilters = false;
            }
            break;
          case 'Rating':
            if (value is String) {
              String ratingStr = value.replaceAll('+ Stars', '');
              double minRating = double.tryParse(ratingStr) ?? 0.0;
              if ((app.ratingAvg ?? 0.0) < minRating) passesFilters = false;
            }
            break;
          case 'Capabilities':
            if (value is AppCapability) {
              if (!app.capabilities.contains(value.id)) passesFilters = false;
            }
            break;
        }

        if (!passesFilters) break;
      }

      if (passesFilters && lowercaseQuery.isNotEmpty) {
        passesFilters = app.name.toLowerCase().contains(lowercaseQuery);
      }

      return passesFilters;
    }).toList();

    final Comparator<App>? comparator = _getSortComparator();
    if (comparator != null) {
      result.sort(comparator);
    }

    filteredApps = result;
  }

  void setIsLoading(bool value) {
    isLoading = value;
    notifyListeners();
  }

  void _beginCatalogLoad() {
    _activeCatalogLoads++;
    if (!isLoading) setIsLoading(true);
  }

  void _endCatalogLoad(int account) {
    if (account != _accountEpoch) return;
    _activeCatalogLoads--;
    if (_activeCatalogLoads == 0 && isLoading) setIsLoading(false);
  }

  void setSelectedChatAppId(String? appId) {
    final newAppId = appId ?? "";
    if (selectedChatAppId != newAppId) {
      selectedChatAppId = newAppId;
      // Only notify if there are listeners specifically for chat app selection
      // Apps page doesn't need to rebuild for this change
      // notifyListeners(); // Commented out to prevent apps page rebuilds
    }
  }

  App? getSelectedApp() {
    return apps.firstWhereOrNull((p) => p.id == selectedChatAppId);
  }

  void setAppLoading(int index, bool value) {
    if (index >= 0 && index < appLoading.length) {
      // Boundary check
      if (appLoading[index] != value) {
        appLoading[index] = value;
        notifyListeners(); // This should notify as it affects UI state
      }
    } else {
      Logger.debug("Error: Attempted to set loading state for invalid index $index");
    }
  }

  void clearSearchQuery() {
    searchQuery = '';
    filterApps(); // Re-apply filters without search
    notifyListeners();
  }

  /// Loads what the app catalog (Settings → Integrations) draws. Keyed on [groupedApps], not [apps]:
  /// start-up fills [apps] from the cache, but only a catalog fetch fills the groups.
  Future<void> ensureCatalogLoaded() async {
    if (groupedApps.isEmpty) await getApps();
    if (popularApps.isEmpty) await getPopularApps();
  }

  Future<void> getApps() {
    final inFlight = _appsLoad;
    if (inFlight != null) return inFlight;

    final completer = Completer<void>();
    final sharedLoad = completer.future;
    _appsLoad = sharedLoad;
    unawaited(() async {
      try {
        await _loadApps();
        completer.complete();
      } catch (error, stackTrace) {
        completer.completeError(error, stackTrace);
      } finally {
        if (identical(_appsLoad, sharedLoad)) _appsLoad = null;
      }
    }());
    return sharedLoad;
  }

  Future<void> _loadApps() async {
    final account = _accountEpoch;
    _beginCatalogLoad();

    try {
      // Performance optimization: Load from cache first for immediate UI
      if (apps.isEmpty) {
        setAppsFromCache();
      }

      // Fetch grouped apps and user's enabled app IDs in parallel
      final results = await Future.wait([
        retrieveAppsGroupedOverride?.call() ?? retrieveAppsGrouped(offset: 0, limit: 20, includeReviews: true),
        getEnabledAppsOverride?.call() ?? getEnabledAppsServer(),
      ]);
      if (account != _accountEpoch) return;
      final groups = results[0] as List<Map<String, dynamic>>;
      final enabledAppIds = (results[1] as List<String>).toSet();

      groupedApps = groups;

      // Flatten for search/filter views
      final List<App> flat = [];
      for (final g in groups) {
        final List<App> data = (g['data'] as List<App>? ?? <App>[]);
        flat.addAll(data);
      }
      apps = flat;

      // Set enabled state from server
      for (final app in apps) {
        app.enabled = enabledAppIds.contains(app.id);
      }

      appLoading = List.filled(apps.length, false, growable: true);

      // Delay filtering to prevent UI freezing with large datasets
      await Future.delayed(const Duration(milliseconds: 50));
      if (account != _accountEpoch) return;
      filterApps();
      updatePrefApps();
    } catch (e) {
      Logger.debug('Error loading apps: $e');
      // Fallback to cached data
      if (account == _accountEpoch) setAppsFromCache();
    } finally {
      _endCatalogLoad(account);
    }
  }

  Future<void> getPopularApps() {
    final inFlight = _popularAppsLoad;
    if (inFlight != null) return inFlight;

    final completer = Completer<void>();
    final sharedLoad = completer.future;
    _popularAppsLoad = sharedLoad;
    unawaited(() async {
      try {
        await _loadPopularApps();
        completer.complete();
      } catch (error, stackTrace) {
        completer.completeError(error, stackTrace);
      } finally {
        if (identical(_popularAppsLoad, sharedLoad)) _popularAppsLoad = null;
      }
    }());
    return sharedLoad;
  }

  Future<void> _loadPopularApps() async {
    final account = _accountEpoch;
    _beginCatalogLoad();
    try {
      final popular = await (retrievePopularAppsOverride?.call() ?? retrievePopularApps());
      if (account == _accountEpoch) popularApps = popular;
    } catch (e) {
      Logger.debug('Error loading popular apps: $e');
      // Fallback to cached data or empty list
      if (account == _accountEpoch) popularApps = [];
    } finally {
      _endCatalogLoad(account);
    }
  }

  void updateLocalApp(App app) {
    var idx = apps.indexWhere((element) => element.id == app.id);
    if (idx != -1) {
      apps[idx] = app;

      // Update filtered apps in place for better performance
      var filteredIdx = filteredApps.indexWhere((element) => element.id == app.id);
      if (filteredIdx != -1) {
        filteredApps[filteredIdx] = app;
      }

      // Debounced preference update to prevent database locks
      updatePrefApps();
      notifyListeners();
    }
  }

  void updateLocalAppReviewResponse(String appId, String response, String reviewId) {
    var idx = apps.indexWhere((element) => element.id == appId);
    if (idx != -1) {
      apps[idx].updateReviewResponse(response, reviewId, DateTime.now());
      updatePrefApps();
      var filteredIdx = filteredApps.indexWhere((element) => element.id == appId);
      if (filteredIdx != -1) {
        filteredApps[filteredIdx] = apps[idx];
      }
      notifyListeners();
    }
  }

  void checkIsAppOwner(String? appUid) {
    final wasAppOwner = isAppOwner;
    if (appUid != null) {
      if (appUid == SharedPreferencesUtil().uid) {
        isAppOwner = true;
      } else {
        isAppOwner = false;
      }
    } else {
      isAppOwner = false;
    }
    // Only notify if the ownership state actually changed
    if (wasAppOwner != isAppOwner) {
      notifyListeners();
    }
  }

  void setIsAppPublicToggled(bool value) {
    if (appPublicToggled != value) {
      appPublicToggled = value;
      notifyListeners();
    }
  }

  Future deleteApp(String appId) async {
    final account = _accountEpoch;
    var res = await deleteAppServer(appId);
    if (account != _accountEpoch) return;
    if (res) {
      var appIndex = apps.indexWhere((app) => app.id == appId);
      if (appIndex != -1) {
        apps.removeAt(appIndex);
        if (appIndex < appLoading.length) {
          appLoading.removeAt(appIndex);
        }
        filteredApps.removeWhere((app) => app.id == appId);
        updatePrefApps();
        final context = globalNavigatorKey.currentState?.context;
        AppSnackbar.showSnackbarSuccess(
          context != null && context.mounted ? context.l10n.appDeletedSuccessfully : 'App deleted successfully',
        );
        notifyListeners();
      } else {
        Logger.debug("Warning: Tried to delete app $appId but it wasn't found in the 'apps' list.");
      }
    } else {
      final context = globalNavigatorKey.currentState?.context;
      AppSnackbar.showSnackbarError(
        context != null && context.mounted
            ? context.l10n.appDeleteFailed
            : 'Failed to delete app. Please try again later.',
      );
    }
  }

  Future<void> toggleAppPublic(String appId, bool value, {String? privateSources}) async {
    final account = _accountEpoch;
    final updated = await changeAppVisibilityServer(appId, value, privateSources: privateSources);
    if (account != _accountEpoch) return;
    if (updated != true) {
      final context = globalNavigatorKey.currentState?.context;
      AppSnackbar.showSnackbarError(
        context != null && context.mounted
            ? context.l10n.somethingWentWrong
            : 'Something went wrong! Please try again later.',
      );
      return;
    }
    appPublicToggled = value;
    var appIndex = apps.indexWhere((app) => app.id == appId);
    if (appIndex != -1) {
      apps[appIndex].private = !value;
      updatePrefApps();
      var filteredIdx = filteredApps.indexWhere((app) => app.id == appId);
      if (filteredIdx != -1) {
        filteredApps[filteredIdx] = apps[appIndex];
      }
      final context = globalNavigatorKey.currentState?.context;
      AppSnackbar.showSnackbarSuccess(
        context != null && context.mounted
            ? context.l10n.appVisibilityChangedSuccessfully
            : 'App visibility changed successfully. It may take a few minutes to reflect.',
      );
      notifyListeners();
    }
    // Refresh apps after a delay to get server-confirmed state
    _scheduleAppsRefresh();
  }

  // Add method to refresh apps after installation/changes
  Timer? _refreshTimer;

  void _scheduleAppsRefresh() {
    // Cancel any existing refresh timer
    _refreshTimer?.cancel();

    // Schedule refresh after a short delay to avoid immediate performance hit
    _refreshTimer = Timer(const Duration(seconds: 2), () {
      if (!isLoading) {
        refreshAppsAfterChange();
      }
    });
  }

  Future<void> refreshAppsAfterChange() async {
    final account = _accountEpoch;
    try {
      Logger.debug('Refreshing apps after installation/change…');
      // Fetch grouped apps and user's enabled app IDs in parallel
      final results = await Future.wait([
        retrieveAppsGroupedOverride?.call() ?? retrieveAppsGrouped(offset: 0, limit: 20, includeReviews: true),
        getEnabledAppsOverride?.call() ?? getEnabledAppsServer(),
      ]);
      if (account != _accountEpoch) return;
      final groups = results[0] as List<Map<String, dynamic>>;
      final enabledAppIds = (results[1] as List<String>).toSet();

      groupedApps = groups;

      // Flatten for search/filter views
      final List<App> flat = [];
      for (final g in groups) {
        final List<App> data = (g['data'] as List<App>? ?? <App>[]);
        flat.addAll(data);
      }
      apps = flat;

      // Set enabled state from server
      for (final app in apps) {
        app.enabled = enabledAppIds.contains(app.id);
      }

      appLoading = List.filled(apps.length, false, growable: true);

      // Refresh popular apps too
      final popular = await (retrievePopularAppsOverride?.call() ?? retrievePopularApps());
      if (account != _accountEpoch) return;
      popularApps = popular;

      // Update filtered apps and preferences
      filterApps();
      updatePrefApps();
      notifyListeners();
    } catch (e) {
      Logger.debug('Error refreshing apps after change: $e');
    }
  }

  // Method to force immediate refresh (useful for critical updates)
  Future<void> forceRefreshApps() async {
    if (isLoading) return;

    _refreshTimer?.cancel(); // Cancel any scheduled refresh
    await refreshAppsAfterChange();
  }

  void setAppsFromCache() {
    final cachedApps = _appsFromCache;
    if (cachedApps.isNotEmpty) {
      apps = List<App>.of(cachedApps);
      filterApps();
      notifyListeners();
    }
  }

  // Performance optimization: Debounced preference updates to prevent database locks
  Timer? _prefsUpdateTimer;

  void updatePrefApps() {
    // Cancel previous timer if still running
    _prefsUpdateTimer?.cancel();

    // Debounce preference updates to avoid frequent writes with large datasets
    _prefsUpdateTimer = Timer(const Duration(milliseconds: 500), () {
      try {
        SharedPreferencesUtil().appsList = apps;
      } catch (e) {
        Logger.debug('Error updating preferences: $e');
      }
    });
  }

  void setApps() {
    apps = List<App>.of(_appsFromCache);
    filterApps();
    notifyListeners();
  }

  // Helper: Checks if app matches current filters (used by _updateFilteredAppStatus)
  bool _doesAppMatchFilters(App app) {
    bool matchesBaseFilters = true;
    if (filters.isNotEmpty) {
      matchesBaseFilters = filters.entries.every((entry) {
        final key = entry.key;
        final value = entry.value;
        bool match = true; // Assume match until proven otherwise

        switch (key) {
          case 'Apps':
            if (value == 'Installed Apps') {
              match = app.enabled;
            } else if (value == 'My Apps') {
              match = app.isOwner(SharedPreferencesUtil().uid);
            }
            break;
          case 'Category':
            if (value is Category) {
              match = app.category == value.id;
            } else {
              match = false;
            }
            break;
          case 'Rating':
            if (value is String) {
              String ratingStr = value.replaceAll('+ Stars', '');
              double minRating = double.tryParse(ratingStr) ?? 0.0;
              match = (app.ratingAvg ?? 0.0) >= minRating;
            } else {
              match = false;
            }
            break;
          case 'Capabilities':
            if (value is AppCapability) {
              match = app.capabilities.contains(value.id);
            } else {
              match = false;
            }
            break;
          default:
            break;
        }
        return match;
      });
    }

    bool matchesSearch = searchQuery.isEmpty || app.name.toLowerCase().contains(searchQuery.toLowerCase());

    return matchesBaseFilters && matchesSearch;
  }

  // Helper: Gets the comparator for sorting
  Comparator<App>? _getSortComparator() {
    if (filters.containsKey('Sort')) {
      final sortValue = filters['Sort'];
      switch (sortValue) {
        case 'A-Z':
          return (a, b) => a.name.toLowerCase().compareTo(b.name.toLowerCase());
        case 'Z-A':
          return (a, b) => b.name.toLowerCase().compareTo(a.name.toLowerCase());
        case 'Highest Rating':
          return (a, b) => (b.ratingAvg ?? -1.0).compareTo(a.ratingAvg ?? -1.0);
        case 'Lowest Rating':
          return (a, b) => (a.ratingAvg ?? -1.0).compareTo(b.ratingAvg ?? -1.0);
        case 'Most Installs':
          return (a, b) => b.installs.compareTo(a.installs);
        default:
          return null;
      }
    }
    return null;
  }

  void _updateFilteredAppStatus(App toggledApp) {
    final bool matchesFiltersNow = _doesAppMatchFilters(toggledApp);
    final int existingIndex = filteredApps.indexWhere((a) => a.id == toggledApp.id);
    final bool isInFilteredList = existingIndex != -1;
    final Comparator<App>? comparator = _getSortComparator();

    if (matchesFiltersNow) {
      if (!isInFilteredList) {
        if (comparator != null && filteredApps.isNotEmpty) {
          int insertIndex = lowerBound(filteredApps, toggledApp, compare: comparator);
          filteredApps.insert(insertIndex, toggledApp);
        } else {
          filteredApps.add(toggledApp);
          if (comparator != null && filteredApps.length > 1) {
            filteredApps.sort(comparator);
          }
        }
      } else {
        filteredApps[existingIndex] = toggledApp;
      }
    } else {
      if (isInFilteredList) {
        filteredApps.removeAt(existingIndex);
      }
    }
  }

  /// Enable/disable [appId] server-side, keeping prefs, local app state, and
  /// failure UX (error dialog) in one owner. Returns whether the toggle stuck.
  /// Apps whose disable waits on an Undo toast; enabling one again cancels the pending disable.
  final Set<String> pendingDisables = {};

  Future<bool> toggleApp(String appId, bool isEnabled, int? idx) async {
    final account = _accountEpoch;
    if (isEnabled) pendingDisables.remove(appId);
    int loadingIndex = -1;
    if (idx != null && idx >= 0 && idx < appLoading.length) {
      loadingIndex = idx;
      if (appLoading[loadingIndex]) return false;
      appLoading[loadingIndex] = true;
      notifyListeners();
    } else if (idx != null) {
      Logger.debug("Warning: Invalid index $idx provided to toggleApp.");
    }

    var prefs = SharedPreferencesUtil();
    bool success = false;
    String? errorMessage;

    try {
      if (isEnabled) {
        final (enabled, detail) = await (enableAppOverride ?? enableAppServer)(appId);
        success = enabled;
        if (!success) {
          final context = globalNavigatorKey.currentState?.context;
          // The backend names the actual cause — an auto-disabled app, a
          // rejected payload — and the generic setup hint is wrong for all of
          // them. Only fall back to it when nothing came back.
          errorMessage = detail.isNotEmpty
              ? detail
              : (context != null && context.mounted
                  ? context.l10n.errorActivatingAppIntegration
                  : 'Error activating the app. If this is an integration app, make sure the setup is completed.');
        } else {
          PlatformManager.instance.analytics.appEnabled(appId);
        }
      } else {
        success = await (disableAppOverride ?? disableAppServer)(appId);
        if (success) {
          PlatformManager.instance.analytics.appDisabled(appId);
        } else {
          final context = globalNavigatorKey.currentState?.context;
          errorMessage = context != null && context.mounted
              ? context.l10n.errorUpdatingAppStatus
              : 'An error occurred while updating the app status.';
        }
      }
    } catch (e) {
      Logger.debug('Error toggling app $appId: $e');
      success = false;
      final context = globalNavigatorKey.currentState?.context;
      errorMessage = context != null && context.mounted
          ? context.l10n.errorUpdatingAppStatus
          : 'An error occurred while updating the app status.';
    }

    if (account != _accountEpoch) return success;

    if (!success && errorMessage != null) {
      final context = globalNavigatorKey.currentState?.context;
      AppDialog.show(
        title: context != null && context.mounted ? context.l10n.error : 'Error',
        content: errorMessage,
        singleButton: true,
      );
    }

    if (success) {
      // Update local preferences for app status
      if (isEnabled) {
        prefs.enableApp(appId);
      } else {
        prefs.disableApp(appId);
      }

      // Update local app state
      var appIndex = apps.indexWhere((a) => a.id == appId);
      if (appIndex != -1) {
        apps[appIndex].enabled = isEnabled;
        App toggledApp = apps[appIndex];

        // Update filtered apps efficiently
        _updateFilteredAppStatus(toggledApp);

        // Debounced preferences update to prevent database locks
        updatePrefApps();
      } else {
        Logger.debug("Error: Toggled app $appId not found in local 'apps' list after successful toggle.");
      }
    }

    // A catalog refresh can shrink appLoading while the toggle is in flight.
    if (loadingIndex >= 0 && loadingIndex < appLoading.length) {
      appLoading[loadingIndex] = false;
    }

    // Refresh apps after successful installation/uninstallation
    if (success) {
      _scheduleAppsRefresh();
    }

    notifyListeners();
    return success;
  }

  // Performance optimization: Dispose method to clean up resources
  @override
  void dispose() {
    _prefsUpdateTimer?.cancel();
    _refreshTimer?.cancel();
    super.dispose();
  }
}
