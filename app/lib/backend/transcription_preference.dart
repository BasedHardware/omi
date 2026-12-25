// Serializes transcription preference changes for one preferences instance.
// Capture must seal admitted audio before the next route becomes visible.
part of 'preferences.dart';

class _TranscriptionPreference {
  _TranscriptionPreference(this._prefs);
  final SharedPreferencesUtil _prefs;

  CustomSttConfig get current {
    if (_leavingPhone case final previous?) return previous;
    if (!foreign) return _stored;
    // Nobody confirmed who they are yet: a recording still being closed keeps its route, never the keys.
    return _prefs.uid.isEmpty || _owner == _prefs.uid ? _stored.withoutCredentials : CustomSttConfig.defaultConfig;
  }

  CustomSttConfig get _stored {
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

  /// Whose choice and keys are stored, from the moment that account's sign-in first ends until another
  /// account has erased them.
  static const ownerKey = 'transcriptionChoiceOwner';

  /// Stored keys that name no account. Whoever signs in next, the keys go; a choice for this phone stays.
  static const _unknown = '?';
  String get _owner => _prefs.getString(ownerKey);
  Future<bool>? _erasure;
  bool _closed = false;

  /// What is stored belongs to an account that is not signed in.
  bool get foreign => _closed || (_owner.isNotEmpty && _owner != _prefs.uid);

  /// Nobody is signed in, whatever uid is still saved: closed until [admit] names an account.
  void close() {
    admit('');
    _closed = true;
  }

  /// Runs before [next] becomes the signed-in account. Null when there is nothing to erase. Otherwise
  /// memory is clean at once, and the answer is false when storage kept something: [next] must not start.
  Future<bool>? admit(String next) {
    if (next.isNotEmpty) _closed = false;
    var owner = _owner.isEmpty ? _prefs.uid : _owner;
    if (owner.isEmpty && _keys.any(_carriesKeys)) owner = _unknown;
    if (owner.isEmpty || owner == next) return null;
    if (_owner.isEmpty) _prefs.saveString(ownerKey, owner).ignore();
    if (next.isEmpty) return null;
    return _eraseOnce();
  }

  Future<bool> _eraseOnce() => _erasure ??= _erase().whenComplete(() => _erasure = null);

  /// A sign-out that wipes this phone wipes the choice too. Answers the keys storage kept: they stay
  /// under their owner's name, so the next account still has to erase them.
  Future<Set<String>> eraseForSignOut() async {
    admit('');
    if (await _eraseOnce()) return const {};
    return {ownerKey, ..._keys.where(_isChoice)};
  }

  Set<String> get _keys => SharedPreferencesUtil._preferences?.getKeys() ?? const {};

  static bool _isChoice(String key) =>
      key.startsWith('customSttConfig') ||
      key.startsWith('sttConfig_') ||
      key.startsWith('sttLanguageOverride_') ||
      key.startsWith('onDeviceTranscription.') ||
      const {'paywallOnDeviceSttConfigId', 'phoneModelOnWifiPending', 'transcriptionModel3'}.contains(key);

  bool _carriesKeys(String key) =>
      key.startsWith('sttConfig_') ||
      (key == 'customSttConfig' && _stored.isEnabled && _stored.provider != SttProvider.onDeviceWhisper);

  Future<bool> _erase() async {
    final preferences = SharedPreferencesUtil._preferences;
    if (preferences == null) return false;
    var erased = false;
    try {
      final stale = _keys.where(_owner == _unknown ? _carriesKeys : _isChoice).toList();
      // With nothing stored the route stays the same, and a recording keeps its connection.
      if (stale.isNotEmpty) _sttRevision++;
      final removals = await Future.wait(stale.map(preferences.remove));
      erased = !removals.contains(false) && await preferences.remove(ownerKey);
    } catch (e) {
      Logger.debug('Transcription choice not erased: ${e.runtimeType}');
    }
    if (erased) return true;
    try {
      // A removal leaves memory even when storage refused it: read it back, or the next try finds nothing.
      await preferences.reload();
      _sttRevision++;
    } catch (e) {
      Logger.debug('Transcription choice not read back: ${e.runtimeType}');
    }
    return false;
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
      if (owner != _prefs.uid || foreign) throw StateError('Transcription owner changed');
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
      }
    } finally {
      if (identical(_sttWrites, done.future)) _sttWrites = null;
      done.complete();
    }
  }
}
