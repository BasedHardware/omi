import 'dart:async';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/on_device/keep_on_phone.dart';
import 'package:omi/services/on_device/on_device_engine.dart';
import 'package:omi/services/on_device/on_device_projection.dart';
import 'package:omi/backend/schema/conversation.dart';

import 'package:omi/services/experiments/on_device_overflow_gate.dart';
import 'package:omi/services/experiments/on_device_runner_gate.dart';
import 'package:omi/services/on_device/on_device_model.dart';
import 'package:omi/services/on_device/on_device_overflow_intake.dart';
import 'package:omi/services/on_device/on_device_provenance.dart';
import 'package:omi/services/on_device/on_device_schedule_policy.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/phone_power_source.dart';
import 'package:omi/services/experiments/phone_first_gate.dart';
import 'package:omi/services/phone_first/phone_first.dart';

/// State every on-device transcription surface reads: whether the feature is on for this reader,
/// their settings, the speech model, the latest scheduling decision and per-conversation
/// provenance.
///
/// [runnerEnabled] is false until [ensureLoaded] reads [OnDeviceRunnerGate] (on unless killed), and
/// turns false again when the runner sees a kill. [isActive] (the surfaces: queue banner, provenance,
/// projection) also needs a consent: on-device STT selected, or the held storefront flag. Users who
/// chose neither see nothing new. [storefrontActive] needs [OnDeviceOverflowGate], which keeps the
/// at-cap offer, its overflow capture and settings, and the held-audio storefront surfaces held.
///
/// The WAL runner owns processing; this controller shares scheduling and persisted provenance.
class OnDeviceTranscriptionController extends ChangeNotifier {
  OnDeviceTranscriptionController({
    OnDeviceSettingsStore? store,
    OnDeviceModel? model,
    PhonePowerSource power = const NativePhonePowerSource(),
    OnDeviceSchedulePolicy policy = const OnDeviceSchedulePolicy(),
    Future<bool> Function()? readGate,
    Future<bool> Function()? readStorefrontGate,
    Future<bool> Function()? readPhoneFirstGate,
    this.canSummarizeOnPhone = false,
    this.manageNativeCustody = true,
    DateTime Function()? clock,
  })  : _store = store,
        _model = model,
        _power = power,
        _policy = policy,
        _readGate = readGate ?? OnDeviceRunnerGate.enabled,
        _readStorefrontGate = readStorefrontGate ?? OnDeviceOverflowGate.read,
        _readPhoneFirstGate = readPhoneFirstGate ?? PhoneFirstGate.enabled,
        _clock = clock ?? DateTime.now;

  static OnDeviceTranscriptionController _instance = OnDeviceTranscriptionController();
  static OnDeviceTranscriptionController get instance => _instance;

  @visibleForTesting
  static set instance(OnDeviceTranscriptionController controller) => _instance = controller;

  OnDeviceSettingsStore? _store;
  OnDeviceModel? _model;
  final PhonePowerSource _power;
  final OnDeviceSchedulePolicy _policy;
  final Future<bool> Function() _readGate;
  final Future<bool> Function() _readStorefrontGate;
  final Future<bool> Function() _readPhoneFirstGate;
  final DateTime Function() _clock;
  bool _storefront = false;
  bool _phoneFirst = false;

  /// Phone-first free tier (SCA-6157 C): the runner is on and `mobile-phone-first-disabled` is not
  /// set. Audio the server kept on this phone is transcribed here automatically (no opt-in, while
  /// charging by default), independent of the held storefront gate ([OnDeviceOverflowGate]).
  bool get phoneFirstActive => _runnerOn && _phoneFirst;

  /// The phone can honour a `kept_on_device` answer: phone-first is active and this phone can run
  /// a speech engine. Only then does sync advertise [PhoneFirst.header].
  bool get phoneFirstCapable =>
      phoneFirstActive && model.engineResolved && !model.detectionFailed && model.status.isSupported;

  Future<void> _syncPhoneFirstCapability() async {
    if (!manageNativeCustody) return;
    PhoneFirst.update(active: phoneFirstActive, capable: phoneFirstCapable);
  }

  /// The runner is on and the held storefront flag is on too: the at-cap offer, the held-audio
  /// phone choices and the Plus meter shortcut.
  bool get storefrontActive => _runnerOn && _storefront;

  /// Settings › Transcription shows the On-Device Transcription row: the held storefront is on,
  /// the reader chose on-device speech, or phone-first has audio waiting or a downloaded model on
  /// this phone. The last two give readers whose audio is transcribed here the schedule and Remove
  /// model without the storefront flag; the overflow opt-in stays behind [storefrontActive].
  bool get settingsEntryVisible {
    if (KeepOnPhone.on) return true; // So it can be turned off.
    if (!_runnerOn) return false;
    if (_storefront || SharedPreferencesUtil().onDeviceSttSelected) return true;
    if (!_phoneFirst) return false;
    final downloaded = model.engineResolved && !model.isOsManaged && model.status.isInstalled;
    return downloaded || pendingSeconds > 0;
  }

  /// Whether this phone can summarize with its built-in model (iPhone 15 Pro or later). False until
  /// the Apple Foundation Models bridge lands; summaries then come from Omi Cloud.
  final bool manageNativeCustody;
  bool canSummarizeOnPhone;
  Future<void> Function(bool now)? runPending;
  Future<bool> Function(String id)? deleteLocalConversation;
  Future<bool> Function(ServerConversation row)? saveLocalConversation;
  Future<void> Function()? cancelRun;
  final completedRecordingNames = <String>{};
  int pendingSeconds = 0;
  double progress = 0;
  bool lastRunFailed = false;
  void markRunFailure(bool failed) {
    lastRunFailed = failed;
    notifyListeners();
  }

  void setPendingSeconds(int seconds) {
    if (seconds == pendingSeconds) return;
    pendingSeconds = seconds;
    notifyListeners();
  }

  void setProgress(double value) {
    progress = value;
    notifyListeners();
  }

  Future<void> transcribeNow({int? seconds}) async {
    await evaluate(pendingAudio: Duration(seconds: seconds ?? pendingSeconds), transcribeNow: true);
    await runPending?.call(true);
  }

  Future<void>? _loading;
  bool _runnerOn = false;
  OnDeviceSettings _settings = const OnDeviceSettings();
  OnDeviceRunDecision? _decision;
  DateTime? _lastRunAt;
  bool _isTranscribing = false;
  final Map<String, OnDeviceProvenance> _provenance = {};

  bool _atCap = false;
  bool _paid = false;
  bool _overflowActive = false;
  void updateEntitlement({required bool atCap, required bool paid}) {
    if (_atCap == atCap && _paid == paid) return;
    _atCap = atCap;
    _paid = paid;
    if (_runnerOn) {
      unawaited(_syncNativeCustody());
      notifyListeners();
    }
  }

  Future<void> _syncNativeCustody() async {
    if (!manageNativeCustody) return;
    // The headless worker also runs drained pendant audio for on-device STT users (charging).
    await SharedPreferencesUtil().saveBool(
        'onDeviceOverflowConfigured',
        _runnerOn &&
            ((_storefront && _settings.enabled) ||
                KeepOnPhone.on ||
                SharedPreferencesUtil().onDeviceSttSelected ||
                _phoneFirst));
    final active = shouldKeepAudioLocal;
    await SharedPreferencesUtil().saveBool('onDeviceOverflowActive', active);
    if (active && !_overflowActive) {
      invalidateOnDeviceOverflowIntake();
    }
    _overflowActive = active;
    if (active) await SharedPreferencesUtil().saveBool('nativeBleStreamingEnabled', false);
    if (Platform.isAndroid) {
      try {
        await AppleBatchEngine.channel.invokeMethod<void>('scheduleBackground', {
          'charging': _settings.schedule == OnDeviceSchedule.whileCharging,
          'schedule': _settings.schedule.storageId
        });
      } catch (_) {/* Foreground runner remains available. */}
    }
  }

  bool get shouldKeepAudioLocal =>
      KeepOnPhone.on || (storefrontActive && _settings.enabled && (_atCap || (_paid && _settings.saveLiveHours)));
  ServerConversation displayConversation(ServerConversation row) => applyOnDeviceProjection(row, enabled: isActive);
  bool get runnerEnabled => _runnerOn;
  bool get isActive => _runnerOn && (_storefront || KeepOnPhone.on || SharedPreferencesUtil().onDeviceSttSelected);

  /// The runner saw the kill switch after this controller loaded: every surface and the native
  /// overflow configuration turn off now. Phone-only audio is untouched.
  Future<void> deactivateForKill() async {
    if (!_runnerOn) return;
    _runnerOn = false;
    notifyListeners();
    if (manageNativeCustody) {
      await SharedPreferencesUtil().saveBool('onDeviceOverflowConfigured', false);
      await SharedPreferencesUtil().saveBool('onDeviceOverflowActive', shouldKeepAudioLocal);
      PhoneFirst.update(active: false, capable: false);
    }
  }

  OnDeviceSettings get settings => _settings;
  OnDeviceModel get model => _model ??= OnDeviceModel.forPlatform();
  OnDeviceRunDecision? get decision => _decision;
  bool get isTranscribing => _isTranscribing;

  /// Reads the gate once; when on, loads settings and checks the model. Safe to call from every
  /// surface's initState.
  Future<void> ensureLoaded() async {
    await (_loading ??= _load());
    await _followSwitch();
    await _syncPhoneFirstCapability();
  }

  /// Another account, or a sign-out that cleared the settings, can change the switch after the load.
  Future<void> _followSwitch() async {
    final keep = KeepOnPhone.on;
    await KeepOnPhone.note(keep);
    if (_settings.keepEverythingOnDevice != keep) {
      _settings = (_store ??= OnDeviceSettingsStore()).load();
      notifyListeners();
    }
    if (shouldKeepAudioLocal != SharedPreferencesUtil().getBool('onDeviceOverflowActive')) await _syncNativeCustody();
  }

  Future<void> _load() async {
    if (!await _readGate()) {
      if (manageNativeCustody) {
        await SharedPreferencesUtil().saveBool('onDeviceOverflowConfigured', false);
        await SharedPreferencesUtil().saveBool('onDeviceOverflowActive', shouldKeepAudioLocal);
        PhoneFirst.update(active: false, capable: false);
      }
      return;
    }
    _settings = (_store ??= OnDeviceSettingsStore()).load();
    try {
      _storefront = await _readStorefrontGate();
    } catch (_) {
      _storefront = false;
    }
    try {
      _phoneFirst = await _readPhoneFirstGate();
    } catch (_) {
      _phoneFirst = false;
    }
    _runnerOn = true;
    model.addListener(notifyListeners);
    model.addListener(_onModelChanged);
    await _syncNativeCustody();
    // The kill gates are evaluated: the subscription read can ask for cloud_held_audio now; uploads
    // carry the header once the model check below says this phone can run an engine.
    await _syncPhoneFirstCapability();
    await model.refresh();
    await _syncPhoneFirstCapability();
    try {
      canSummarizeOnPhone = await AppleBatchEngine().canSummarize();
    } catch (_) {
      canSummarizeOnPhone = false;
    }
    for (final row in SharedPreferencesUtil().cachedConversations) {
      final provenance = OnDeviceProvenance.fromConversation(row);
      if (provenance != null) _provenance[row.id] = provenance;
    }
    notifyListeners();
  }

  Future<void> updateSettings(OnDeviceSettings settings) async {
    if (settings == _settings) return;
    // A text on its way out stops here. The next pass starts by itself.
    if (settings.keepEverythingOnDevice && !_settings.keepEverythingOnDevice) unawaited(cancelRun?.call());
    _settings = settings;
    // Stored before anyone is told: listeners read [KeepOnPhone.on].
    final noted = KeepOnPhone.turn(settings.keepEverythingOnDevice);
    final saved = (_store ??= OnDeviceSettingsStore()).save(settings);
    notifyListeners();
    await noted;
    await saved;
    await _syncNativeCustody();
  }

  /// Runs the policy for [pendingAudio] now and keeps the decision for the UI.
  Future<OnDeviceRunDecision> evaluate(
      {required Duration pendingAudio, bool transcribeNow = false, bool foreground = false}) async {
    final power = await _power.read();
    final decision = _policy.decide(OnDeviceRunInputs(
      schedule: _settings.schedule,
      isCharging: power.isCharging,
      batteryPercent: power.batteryPercent,
      pendingAudio: pendingAudio,
      lastRunAt: _lastRunAt,
      now: _clock(),
      transcribeNowRequested: transcribeNow,
      isForeground: foreground,
      isHot: power.isHot,
    ));
    if (decision != _decision) {
      _decision = decision;
      notifyListeners();
    }
    return decision;
  }

  /// Whether the phone reports serious thermal pressure right now. A run asks between recordings
  /// so a long queue stops once the phone gets hot, not only before it starts.
  Future<bool> phoneIsHot() async => (await _power.read()).isHot;

  void _onModelChanged() => unawaited(_syncPhoneFirstCapability());

  /// Re-reads the phone-first kill (cached ten minutes) so a kill reaches a running app: the
  /// header stops at once. Kept recordings stay on the phone and still transcribe.
  Future<void> refreshPhoneFirst() async {
    if (!_runnerOn) return;
    bool next;
    try {
      next = await _readPhoneFirstGate();
    } catch (_) {
      return;
    }
    if (next == _phoneFirst) return;
    _phoneFirst = next;
    notifyListeners();
    await _syncNativeCustody();
    await _syncPhoneFirstCapability();
  }

  /// Provenance for a conversation transcribed on this phone, or null.
  OnDeviceProvenance? provenanceFor(String conversationId) {
    if (!isActive && !phoneFirstActive) return null;
    final known = _provenance[conversationId];
    if (known != null) return known;
    // Every Home row asks during build; decode the cached list once per change, not once per row.
    final prefs = SharedPreferencesUtil();
    final revision = prefs.cachedConversationsRevision;
    if (_cachedProvenance == null || revision != _cachedProvenanceRevision) {
      final byId = <String, OnDeviceProvenance?>{};
      for (final row in prefs.cachedConversations) {
        byId.putIfAbsent(row.id, () => OnDeviceProvenance.fromConversation(row));
      }
      _cachedProvenance = byId;
      // A read can migrate legacy rows, which is a write: key the cache by the revision after it.
      _cachedProvenanceRevision = prefs.cachedConversationsRevision;
    }
    return _cachedProvenance![conversationId];
  }

  Object? _cachedProvenanceRevision;
  Map<String, OnDeviceProvenance?>? _cachedProvenance;

  /// Called by the on-device pipeline when it finishes a conversation.
  void recordProvenance(String conversationId, OnDeviceProvenance provenance) {
    _provenance[conversationId] = provenance;
    notifyListeners();
  }

  /// Called by the on-device runner around a batch.
  /// [completed] is false for a run cut short by heat: it must not start the "Every few hours"
  /// interval, or the rest of the queue would wait hours after the phone cools.
  void markRun({required bool running, bool completed = true}) {
    if (!running && completed) _lastRunAt = _clock();
    if (_isTranscribing == running) return;
    _isTranscribing = running;
    notifyListeners();
  }

  /// Puts the controller in a known state for widget tests and renders.
  @visibleForTesting
  void debugActivate(
      {OnDeviceSettings settings = const OnDeviceSettings(enabled: true),
      bool transcribing = false,
      bool storefront = true,
      bool phoneFirst = false}) {
    _loading = Future.value();
    _runnerOn = true;
    _storefront = storefront;
    _phoneFirst = phoneFirst;
    _settings = settings;
    _isTranscribing = transcribing;
    model.addListener(notifyListeners);
    notifyListeners();
  }

  @override
  void dispose() {
    _model?.removeListener(notifyListeners);
    _model?.removeListener(_onModelChanged);
    super.dispose();
  }
}
