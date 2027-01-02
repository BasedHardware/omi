import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';

import 'package:omi/backend/http/api/speech_profile.dart';
import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/http/api_result.dart' show ApiExecutionSeams;
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/person.dart';
import 'package:omi/app_globals.dart';
import 'package:omi/pages/settings/language_selection_dialog.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/primary_language.dart';
import 'package:omi/utils/analytics/lag_recorder.dart';
import 'package:omi/utils/platform/platform_manager.dart';

class HomeProvider extends ChangeNotifier {
  /// The two pages of the Home shell, switched at the top of the screen.
  static const int homeTab = 0;
  static const int tasksTab = 1;
  static const int tabCount = 2;

  int _sessionGeneration = 0;
  int _localLanguageRevision = 0;
  Future<void> _languageWrites = Future.value();
  Future<bool>? _localLanguageSave;
  final ApiExecutionSeams? _languageExecution;
  bool _languageDialogOffered = false;
  int selectedIndex = homeTab;
  Function(int idx)? onSelectedIndexChanged;
  final FocusNode chatFieldFocusNode = FocusNode();
  final FocusNode appsSearchFieldFocusNode = FocusNode();
  final FocusNode convoSearchFieldFocusNode = FocusNode();
  final FocusNode memoriesSearchFieldFocusNode = FocusNode();
  bool isAppsSearchFieldFocused = false;
  bool isChatFieldFocused = false;
  bool isConvoSearchFieldFocused = false;
  bool isMemoriesSearchFieldFocused = false;
  bool showConvoSearchBar = false;
  bool hasSpeakerProfile = true;

  /// Whether [hasSpeakerProfile] came from a successful server read (or the voice flow just ran).
  /// A failed read leaves [hasSpeakerProfile] as it was, and voice setup must not take
  /// that as the owner's voice being in place.
  bool speakerProfileKnown = false;

  /// The owner-profile read; replaceable in tests.
  @visibleForTesting
  Future<bool?> Function() speakerProfileStatus = userSpeakerProfileStatus;
  bool isLoading = false;
  String userPrimaryLanguage = SharedPreferencesUtil().userPrimaryLanguage;
  bool hasSetPrimaryLanguage = SharedPreferencesUtil().hasSetPrimaryLanguage;

  /// Offline floor for the served list. Not dead code — a first run with no
  /// network shows this.
  static const Map<String, String> _bundledLanguages = {
    // Top languages first
    'English': 'en',
    'English (US)': 'en-US',
    'English (UK)': 'en-GB',
    'English (Australia)': 'en-AU',
    'English (New Zealand)': 'en-NZ',
    'English (India)': 'en-IN',
    'Spanish': 'es',
    'Spanish (Latin America)': 'es-419',
    'Chinese (Mandarin, Simplified)': 'zh',
    'Chinese (Mandarin, Simplified, CN)': 'zh-CN',
    'Chinese (Mandarin, Simplified, Hans)': 'zh-Hans',
    'Hindi': 'hi',
    'Portuguese': 'pt',
    'Portuguese (Brazil)': 'pt-BR',
    'Portuguese (Portugal)': 'pt-PT',
    'Russian': 'ru',
    'Japanese': 'ja',
    'German': 'de',
    // Other languages alphabetically
    'Arabic': 'ar',
    'Belarusian': 'be',
    'Bengali': 'bn',
    'Bosnian': 'bs',
    'Bulgarian': 'bg',
    'Catalan': 'ca',
    'Chinese (Mandarin, Traditional)': 'zh-TW',
    'Chinese (Mandarin, Traditional, Hant)': 'zh-Hant',
    'Chinese (Cantonese, Traditional)': 'zh-HK',
    'Croatian': 'hr',
    'Czech': 'cs',
    'Danish': 'da',
    'Danish (Denmark)': 'da-DK',
    'Dutch': 'nl',
    'Estonian': 'et',
    'Finnish': 'fi',
    'Flemish': 'nl-BE',
    'French': 'fr',
    'French (Canada)': 'fr-CA',
    'German (Switzerland)': 'de-CH',
    'Greek': 'el',
    'Hebrew': 'he',
    'Hungarian': 'hu',
    'Indonesian': 'id',
    'Italian': 'it',
    'Kannada': 'kn',
    'Korean': 'ko',
    'Korean (Korea)': 'ko-KR',
    'Latvian': 'lv',
    'Lithuanian': 'lt',
    'Macedonian': 'mk',
    'Malay': 'ms',
    'Marathi': 'mr',
    'Norwegian': 'no',
    'Persian': 'fa',
    'Punjabi': 'pa',
    'Polish': 'pl',
    'Romanian': 'ro',
    'Serbian': 'sr',
    'Slovak': 'sk',
    'Slovenian': 'sl',
    'Swedish': 'sv',
    'Swedish (Sweden)': 'sv-SE',
    'Tagalog': 'tl',
    'Tamil': 'ta',
    'Telugu': 'te',
    'Thai': 'th',
    'Thai (Thailand)': 'th-TH',
    'Turkish': 'tr',
    'Ukrainian': 'uk',
    'Urdu': 'ur',
    'Vietnamese': 'vi',
  };

  Map<String, String>? _serverLanguages;

  Map<String, String> get availableLanguages => _serverLanguages ?? _bundledLanguages;

  /// Cached list first so the UI never waits, then the server's. A failed fetch
  /// leaves whatever the picker already had.
  Future<void> loadAvailableLanguages({Future<Map<String, String>?> Function()? fetch}) async {
    final cached = SharedPreferencesUtil().cachedAvailableLanguages;
    if (cached.isNotEmpty) {
      final restored = _decodeLanguages(cached);
      if (restored != null) {
        _serverLanguages = restored;
        notifyListeners();
      }
    }

    final generation = _sessionGeneration;
    Map<String, String>? fetched;
    try {
      fetched = await (fetch ?? getAvailableLanguages)();
    } catch (e) {
      Logger.debug('Error loading available languages: $e');
      return;
    }
    if (fetched == null || fetched.isEmpty || generation != _sessionGeneration) return;

    SharedPreferencesUtil().cachedAvailableLanguages = jsonEncode(fetched);
    _serverLanguages = fetched;
    notifyListeners();
  }

  static Map<String, String>? _decodeLanguages(String raw) {
    try {
      final decoded = jsonDecode(raw);
      if (decoded is! Map || decoded.isEmpty) return null;
      return {for (final entry in decoded.entries) entry.key as String: entry.value as String};
    } catch (_) {
      return null;
    }
  }

  HomeProvider({ApiExecutionSeams? languageExecution}) : _languageExecution = languageExecution {
    chatFieldFocusNode.addListener(_onFocusChange);
    appsSearchFieldFocusNode.addListener(_onFocusChange);
    convoSearchFieldFocusNode.addListener(_onConvoSearchFocusChange);
    memoriesSearchFieldFocusNode.addListener(_onFocusChange);
  }

  void clearUserData() {
    _sessionGeneration++;
    _languageDialogOffered = false;
    selectedIndex = homeTab;
    isAppsSearchFieldFocused = false;
    isChatFieldFocused = false;
    isConvoSearchFieldFocused = false;
    isMemoriesSearchFieldFocused = false;
    showConvoSearchBar = false;
    hasSpeakerProfile = false;
    speakerProfileKnown = false;
    isLoading = false;
    userPrimaryLanguage = '';
    hasSetPrimaryLanguage = false;
    chatFieldFocusNode.unfocus();
    appsSearchFieldFocusNode.unfocus();
    convoSearchFieldFocusNode.unfocus();
    memoriesSearchFieldFocusNode.unfocus();
    notifyListeners();
  }

  void _onFocusChange() {
    isChatFieldFocused = chatFieldFocusNode.hasFocus;
    isAppsSearchFieldFocused = appsSearchFieldFocusNode.hasFocus;
    isMemoriesSearchFieldFocused = memoriesSearchFieldFocusNode.hasFocus;
    notifyListeners();
  }

  void _onConvoSearchFocusChange() {
    isConvoSearchFieldFocused = convoSearchFieldFocusNode.hasFocus;
    // Don't auto-hide search bar when focus is lost - the widget will handle visibility
    // based on whether there's an active search query
    notifyListeners();
  }

  /// Set by Home: scrolls its list to the newest row.
  VoidCallback? onShowNewest;

  /// Home's list at its newest row. A finished capture uses it, so the row it made is on screen when
  /// the reader goes back, not somewhere below (C13).
  void showNewestOnHome() {
    setIndex(homeTab);
    onShowNewest?.call();
  }

  void setIndex(int index) {
    selectedIndex = index;
    onSelectedIndexChanged?.call(index);
    lagHomeTabChanged?.call(index);
    notifyListeners();
  }

  void toggleConvoSearchBar() {
    showConvoSearchBar = !showConvoSearchBar;
    if (showConvoSearchBar) {
      // Focus the search field when showing the search bar
      // Use a post-frame callback for reliability.
      WidgetsBinding.instance.addPostFrameCallback((_) {
        convoSearchFieldFocusNode.requestFocus();
      });
    } else {
      // Clear search and unfocus when hiding
      convoSearchFieldFocusNode.unfocus();
    }
    notifyListeners();
  }

  void hideConvoSearchBar() {
    if (showConvoSearchBar) {
      showConvoSearchBar = false;
      convoSearchFieldFocusNode.unfocus();
      notifyListeners();
    }
  }

  void setIsLoading(bool loading) {
    isLoading = loading;
    notifyListeners();
  }

  void setSpeakerProfile(bool? value) {
    hasSpeakerProfile = value ?? SharedPreferencesUtil().hasSpeakerProfile;
    notifyListeners();
  }

  /// Reads the owner's voice profile again without Home's loading state; voice setup calls it when
  /// the startup read failed.
  Future<void> refreshSpeakerProfile() async {
    final generation = _sessionGeneration;
    bool? res;
    try {
      res = await speakerProfileStatus();
    } catch (_) {} // omi-ux-allow: silent-catch -- the profile stays unknown; voice setup shows Try Again
    if (generation != _sessionGeneration || res == null) return;
    speakerProfileKnown = true;
    SharedPreferencesUtil().hasSpeakerProfile = res;
    setSpeakerProfile(res);
  }

  Future setupHasSpeakerProfile() async {
    final generation = _sessionGeneration;
    setIsLoading(true);
    bool? status;
    try {
      status = await speakerProfileStatus();
    } catch (_) {} // omi-ux-allow: silent-catch -- the profile stays unknown; voice setup shows Try Again
    if (generation != _sessionGeneration) return;
    speakerProfileKnown = status != null;
    // A failed read is not an enrolment: leave what is stored alone.
    if (status == null) return setIsLoading(false);
    setSpeakerProfile(status);
    SharedPreferencesUtil().hasSpeakerProfile = status;
    Logger.debug('_setupHasSpeakerProfile: ${SharedPreferencesUtil().hasSpeakerProfile}');
    PlatformManager.instance.analytics.setUserAttribute('Speaker Profile', SharedPreferencesUtil().hasSpeakerProfile);

    setIsLoading(false);
    notifyListeners();
  }

  /// Loads the picker options, then runs primary-language setup — but only if
  /// the session survived the request. setupUserPrimaryLanguage captures the
  /// generation when it starts, which is too late to notice a sign-out that
  /// happened while the options were still loading.
  Future<void> loadLanguagesThenSetupPrimary({Future<Map<String, String>?> Function()? fetch}) async {
    final generation = _sessionGeneration;
    await loadAvailableLanguages(fetch: fetch);
    if (generation != _sessionGeneration) return;
    await setupUserPrimaryLanguage();
  }

  Future<void> setupUserPrimaryLanguage({Future<String?> Function()? fetchPrimaryLanguage}) async {
    final prefs = SharedPreferencesUtil();
    bool hasLocalLanguage() =>
        prefs.pendingPrimaryLanguage.isNotEmpty ||
        (prefs.hasSetPrimaryLanguage && prefs.userPrimaryLanguage.isNotEmpty);
    if (hasLocalLanguage()) return;

    final generation = _sessionGeneration;
    try {
      final language = await (fetchPrimaryLanguage ?? getUserPrimaryLanguage)();
      if (generation != _sessionGeneration || hasLocalLanguage()) return;
      if (language == null) {
        // User hasn't set a primary language yet
        userPrimaryLanguage = '';
        hasSetPrimaryLanguage = false;

        // Show language dialog after a short delay to ensure UI is ready. Not during onboarding:
        // it has its own language step, and the required sheet would cover whichever step a
        // relaunch resumed on, consent included (#20788). A returning person on a new install is
        // past onboarding but still has to agree first.
        Future.delayed(const Duration(milliseconds: 500), () {
          if (generation == _sessionGeneration &&
              SharedPreferencesUtil().onboardingCompleted &&
              SharedPreferencesUtil().aiConsentGiven &&
              globalNavigatorKey.currentContext != null) {
            showLanguageDialogIfNeeded(globalNavigatorKey.currentContext!);
          }
        });
      } else {
        userPrimaryLanguage = language;
        hasSetPrimaryLanguage = true;
        SharedPreferencesUtil().userPrimaryLanguage = language;
        SharedPreferencesUtil().hasSetPrimaryLanguage = true;
        PlatformManager.instance.analytics.setUserAttribute('Primary Language', language);
      }
      Logger.debug('setupUserPrimaryLanguage: $language, hasSet: $hasSetPrimaryLanguage');
    } catch (e) {
      if (generation != _sessionGeneration || hasLocalLanguage()) return;
      Logger.debug('Error setting up user primary language: $e');
      userPrimaryLanguage = '';
      hasSetPrimaryLanguage = false;
    }
    notifyListeners();
    return;
  }

  /// Opens the language picker once per session when no language is saved.
  /// The sheet is closable; closing it keeps the default language and this
  /// does not reopen it on the next Home rebuild.
  void showLanguageDialogIfNeeded(BuildContext context) {
    if (hasSetPrimaryLanguage || _languageDialogOffered) return;
    _languageDialogOffered = true;
    LanguageSelectionDialog.show(context);
  }

  /// Onboarding commits the choice before letting the user continue.
  Future<bool> saveOnboardingPrimaryLanguage(String language, {required UserProvider userProvider}) async {
    final prefs = SharedPreferencesUtil();
    final owner = prefs.uid;
    final generation = _sessionGeneration;
    final revision = ++_localLanguageRevision;
    try {
      // Keep the latest choice in an account-scoped outbox. If the process
      // stops during the local save, the next sync can finish it from here.
      bool isLatest() => generation == _sessionGeneration && owner == prefs.uid && revision == _localLanguageRevision;
      final save = prefs.queuePrimaryLanguage(language).then((queued) async {
        return queued && isLatest() && await prefs.savePrimaryLanguage(language);
      });
      _localLanguageSave = save;
      try {
        if (!await save || !isLatest()) return false;
      } finally {
        if (identical(_localLanguageSave, save)) _localLanguageSave = null;
      }
      _publishPrimaryLanguage(language);
      unawaited(syncPendingPrimaryLanguage(userProvider));
      return true;
    } catch (e) {
      Logger.debug('Error saving onboarding primary language: $e');
      return false;
    }
  }

  Future<void> syncPendingPrimaryLanguage(UserProvider userProvider) async {
    await _queueLanguageWrite((isCurrent) async {
      final prefs = SharedPreferencesUtil();
      final language = prefs.pendingPrimaryLanguage;
      if (prefs.uid.isEmpty || language.isEmpty) return false;
      final revision = _localLanguageRevision;
      bool isLatest() => isCurrent() && revision == _localLanguageRevision;

      final localSave = _localLanguageSave;
      if (localSave != null && (!await localSave || !isLatest())) return false;
      if (!prefs.hasSetPrimaryLanguage || prefs.userPrimaryLanguage != language) {
        if (!await prefs.savePrimaryLanguage(language) || !isLatest()) return false;
      }
      if (!hasSetPrimaryLanguage || userPrimaryLanguage != language) _publishPrimaryLanguage(language);
      final mode = await setUserPrimaryLanguage(language, canSend: isLatest, execution: _languageExecution);
      if (mode == null || !isLatest()) return false;

      userProvider.updateSingleLanguageModeLocally(mode);
      if (isLatest()) await prefs.clearPendingPrimaryLanguage();
      return true;
    });
  }

  /// Settings commits the choice only after the server accepts it.
  Future<bool> updateUserPrimaryLanguage(String language, {UserProvider? userProvider}) {
    final revision = _localLanguageRevision;
    return _queueLanguageWrite((isCurrent) async {
      bool isLatest() => isCurrent() && revision == _localLanguageRevision;
      if (!isLatest()) return false;
      final mode = await setUserPrimaryLanguage(language, canSend: isLatest, execution: _languageExecution);
      if (mode == null || !isLatest()) return false;

      final prefs = SharedPreferencesUtil();
      if (prefs.pendingPrimaryLanguage.isNotEmpty) {
        await prefs.clearPendingPrimaryLanguage();
        if (!isLatest()) return false;
      }
      if (!await prefs.savePrimaryLanguage(language) || !isLatest()) return false;
      userProvider?.updateSingleLanguageModeLocally(mode);
      _publishPrimaryLanguage(language);
      return true;
    });
  }

  // Serialize PATCHes so a slow request for an older choice cannot finish
  // after the latest choice, including when Settings and a retry overlap.
  Future<bool> _queueLanguageWrite(Future<bool> Function(bool Function()) write) async {
    final prefs = SharedPreferencesUtil();
    final owner = prefs.uid;
    final generation = _sessionGeneration;
    bool isCurrent() => generation == _sessionGeneration && owner == prefs.uid;

    final previous = _languageWrites;
    final done = Completer<void>();
    _languageWrites = done.future;
    try {
      await previous;
      return isCurrent() && await write(isCurrent);
    } catch (e) {
      Logger.debug('Error syncing primary language: $e');
      return false;
    } finally {
      done.complete();
    }
  }

  void _publishPrimaryLanguage(String language) {
    userPrimaryLanguage = language;
    hasSetPrimaryLanguage = true;
    PlatformManager.instance.analytics.setUserAttribute('Primary Language', language);
    notifyListeners();
  }

  String getLanguageName(String code) {
    // A stored code can outlive the list that offered it.
    return primaryLanguageOption(availableLanguages, code, fallback: _bundledLanguages)?.key ?? code;
  }

  Future setUserPeople() async {
    final generation = _sessionGeneration;
    final response = await getAllPeople();
    if (generation != _sessionGeneration) return;
    if (response != null) {
      SharedPreferencesUtil().cachedPeople =
          preserveCachedPeopleStats(response.people, SharedPreferencesUtil().cachedPeople);
    }
    notifyListeners();
  }

  @override
  void dispose() {
    _sessionGeneration++;
    chatFieldFocusNode.removeListener(_onFocusChange);
    appsSearchFieldFocusNode.removeListener(_onFocusChange);
    convoSearchFieldFocusNode.removeListener(_onConvoSearchFocusChange);
    memoriesSearchFieldFocusNode.removeListener(_onFocusChange);
    memoriesSearchFieldFocusNode.dispose();
    chatFieldFocusNode.dispose();
    appsSearchFieldFocusNode.dispose();
    convoSearchFieldFocusNode.dispose();
    onSelectedIndexChanged = null;
    onShowNewest = null;
    super.dispose();
  }
}
