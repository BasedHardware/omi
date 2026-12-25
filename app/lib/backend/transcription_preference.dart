// Serializes transcription preference changes for one preferences instance.
// Capture must seal admitted audio before the next route becomes visible.
part of 'preferences.dart';

class _TranscriptionPreference {
  _TranscriptionPreference(this._prefs);
  final SharedPreferencesUtil _prefs;

  CustomSttConfig get current {
    if (_leavingPhone case final previous?) return previous;
    final configJson = _prefs.getString('customSttConfig');
    if (configJson.isEmpty) return CustomSttConfig.defaultConfig;
    try {
      return CustomSttConfig.fromJson(jsonDecode(configJson));
    } catch (e, stack) {
      Logger.debug('Error parsing customSttConfig: $e');
      Logger.debug('Stack: $stack');
      return CustomSttConfig.defaultConfig;
    }
  }

  CustomSttConfig? _leavingPhone;
  Future<void>? _sttWrites;
  bool get writePending => _sttWrites != null;
  int _sttRevision = 0;
  int get revision => _sttRevision;

  Future<bool> save(CustomSttConfig value) async {
    final owner = _prefs.uid;
    final prior = _sttWrites;
    final done = Completer<void>();
    _sttWrites = done.future;
    try {
      if (prior != null) await prior;
      if (owner != _prefs.uid) throw StateError('Transcription owner changed');
      final previous = current;
      final local = value.provider == SttProvider.onDeviceWhisper;
      if (local != (previous.provider == SttProvider.onDeviceWhisper)) {
        await SharedPreferencesUtil.beforeSttRouteChange?.call();
        if (owner != _prefs.uid) throw StateError('Transcription owner changed');
      }
      // SharedPreferences changes its in-memory value synchronously, before
      // the caller can notify capture and before the platform write returns.
      final changed = previous.sttConfigId != value.sttConfigId;
      // Until leaving the phone succeeds, both the socket and WAL continue
      // to see the previous private route, including during a failed write.
      if (!local && previous.provider == SttProvider.onDeviceWhisper) _leavingPhone = previous;
      if (changed && _leavingPhone == null) _sttRevision++;
      final periodBegun =
          OwnProviderPeriods._isOwn(value) ? OwnProviderPeriods._begin(OwnProviderPeriods._nowSeconds()) : null;
      try {
        if (!await _prefs.saveString('customSttConfig', jsonEncode(value.toJson()))) {
          throw StateError('Transcription preference was not saved');
        }
        if (_leavingPhone != null) _sttRevision++;
        return true;
      } catch (_) {
        if (owner == _prefs.uid && changed) {
          _sttRevision++;
          await _prefs.saveString('customSttConfig', jsonEncode(previous.toJson()));
        }
        rethrow;
      } finally {
        _leavingPhone = null;
        await periodBegun;
        await OwnProviderPeriods._endIfOmi(_prefs);
      }
    } finally {
      if (identical(_sttWrites, done.future)) _sttWrites = null;
      done.complete();
    }
  }
}

/// "This phone" as the transcription source belongs to the phone, for the next account too: without
/// it new sound goes to Omi. It holds no API key. The second key says that a paid plan may end it.
abstract final class PhoneSttChoice {
  static const keys = {'customSttConfig', 'paywallOnDeviceSttConfigId'};
}

/// Sign-out erases the provider configs with their API keys. Only an account's choice not to send
/// raw audio stays, so choosing a provider again does not turn it back on.
extension RawAudioChoice on SharedPreferencesUtil {
  static const offUidsKey = 'rawAudioToOmiOffUids';

  /// What "Send raw audio to Omi" starts as for a provider with no saved config.
  bool get sendRawAudioToOmiByDefault => !getStringList(offUidsKey).contains(uid);

  Future<void> _keepRawAudioChoice() async {
    final configs = [customSttConfig, for (final p in SttProvider.values) getConfigForProvider(p)]
        .nonNulls
        .where(OwnProviderPeriods._isOwn);
    if (uid.isEmpty || configs.isEmpty) return;
    await saveStringList(offUidsKey, [
      ...getStringList(offUidsKey).where((u) => u != uid),
      if (configs.any((c) => !c.sendRawAudioToOmi)) uid,
    ]);
  }
}
