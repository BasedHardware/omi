import 'package:omi/backend/http/api/speaker_tag_prompts.dart' as api;
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/gen/speaker_tag_prompts_wire.g.dart';
import 'package:omi/providers/base_provider.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/logger.dart';

/// The two voice-recognition switches in Settings: whether Omi asks who is speaking, and whether
/// it keeps voice profiles of other people. The questions themselves are on the Review screen.
class SpeakerTagPromptsProvider extends BaseProvider {
  SpeakerTagPromptsProvider({
    Future<ApiResult<GeneratedVoiceProfileSettings>> Function()? fetchSettings,
    Future<ApiResult<GeneratedVoiceProfileSettings>> Function({
      bool? speakerTagPromptsEnabled,
      bool? saveOtherVoiceProfiles,
      required String source,
    })? updateSettings,
    void Function(RegisteredEvent)? emit,
  })  : _fetchSettings = fetchSettings ?? api.getVoiceProfileSettings,
        _updateSettings = updateSettings ?? api.updateVoiceProfileSettings,
        _emit = emit ?? const TypedEvents().emit;

  final Future<ApiResult<GeneratedVoiceProfileSettings>> Function() _fetchSettings;
  final Future<ApiResult<GeneratedVoiceProfileSettings>> Function({
    bool? speakerTagPromptsEnabled,
    bool? saveOtherVoiceProfiles,
    required String source,
  }) _updateSettings;
  final void Function(RegisteredEvent) _emit;

  bool _isDisposed = false;
  int _sessionGeneration = 0;

  bool saveOtherVoiceProfiles = true;
  bool speakerTagPromptsEnabled = true;
  bool settingsLoaded = false;

  bool _isCurrent(int generation) => !_isDisposed && generation == _sessionGeneration;

  Future<void> loadSettings() async {
    if (_isDisposed) return;
    final generation = _sessionGeneration;
    final result = await _fetchSettings();
    if (!_isCurrent(generation)) return;
    final GeneratedVoiceProfileSettings settings;
    switch (result) {
      case ApiSuccess(:final data):
        settings = data;
      case ApiFailure(:final problem):
        // Leave the switches disabled rather than showing a guessed value.
        Logger.debug('voice profile settings unavailable: $problem');
        return;
    }
    saveOtherVoiceProfiles = settings.saveOtherVoiceProfiles;
    speakerTagPromptsEnabled = settings.speakerTagPromptsEnabled;
    settingsLoaded = true;
    notifyListeners();
  }

  /// Returns false and restores the previous value when the server rejects the change.
  Future<bool> setSaveOtherVoiceProfiles(
    bool enabled, {
    required bool fromFirstPrompt,
  }) async {
    if (_isDisposed) return false;
    final previous = saveOtherVoiceProfiles;
    saveOtherVoiceProfiles = enabled;
    notifyListeners();
    final generation = _sessionGeneration;
    final settings = _settingsOrNull(
      await _updateSettings(
        saveOtherVoiceProfiles: enabled,
        source: fromFirstPrompt ? 'first_prompt' : 'settings',
      ),
    );
    if (!_isCurrent(generation)) return false;
    _emit(
      VoiceProfileSettingToggled(
        setting: VoiceProfileSettingToggledSetting.saveOtherVoices,
        enabled: enabled,
        source:
            fromFirstPrompt ? VoiceProfileSettingToggledSource.firstPrompt : VoiceProfileSettingToggledSource.settings,
        succeeded: settings != null,
      ),
    );
    if (settings == null) {
      saveOtherVoiceProfiles = previous;
      notifyListeners();
      return false;
    }
    saveOtherVoiceProfiles = settings.saveOtherVoiceProfiles;
    notifyListeners();
    return true;
  }

  Future<bool> setSpeakerTagPromptsEnabled(bool enabled) async {
    if (_isDisposed) return false;
    final previous = speakerTagPromptsEnabled;
    speakerTagPromptsEnabled = enabled;
    notifyListeners();
    final generation = _sessionGeneration;
    final settings = _settingsOrNull(
      await _updateSettings(
        speakerTagPromptsEnabled: enabled,
        source: 'settings',
      ),
    );
    if (!_isCurrent(generation)) return false;
    _emit(
      VoiceProfileSettingToggled(
        setting: VoiceProfileSettingToggledSetting.tagPrompts,
        enabled: enabled,
        source: VoiceProfileSettingToggledSource.settings,
        succeeded: settings != null,
      ),
    );
    if (settings == null) {
      speakerTagPromptsEnabled = previous;
      notifyListeners();
      return false;
    }
    speakerTagPromptsEnabled = settings.speakerTagPromptsEnabled;
    notifyListeners();
    return true;
  }

  void clearUserData() {
    _sessionGeneration++;
    saveOtherVoiceProfiles = true;
    speakerTagPromptsEnabled = true;
    settingsLoaded = false;
    notifyListeners();
  }

  @override
  void dispose() {
    _isDisposed = true;
    _sessionGeneration++;
    super.dispose();
  }

  static GeneratedVoiceProfileSettings? _settingsOrNull(
    ApiResult<GeneratedVoiceProfileSettings> result,
  ) {
    switch (result) {
      case ApiSuccess(:final data):
        return data;
      case ApiFailure(:final problem):
        // The caller restores the previous switch value and reports succeeded=false.
        Logger.debug('voice profile settings update failed: $problem');
        return null;
    }
  }
}
