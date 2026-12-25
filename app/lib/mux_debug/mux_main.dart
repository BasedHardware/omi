// MUX debug entrypoint. build.sh copies this file to <worktree>/app/mux_debug/mux_main.dart (git-excluded)
// and builds with `-t mux_debug/mux_main.dart`, so no tracked app file is patched.
//
// It runs the real app (`omi.main()`) and only adds debug-build VM-service extensions that call the same
// production entrypoints the UI uses (sign-in, PaywallRouter, settings destinations, conversation detail).
// Inert in profile/release builds (kDebugMode).
import 'dart:convert';
import 'dart:io';
import 'dart:developer' as developer;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:permission_handler_platform_interface/permission_handler_platform_interface.dart';
import 'package:provider/provider.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/http/api/conversations.dart' as conversations_api;
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/main.dart' as omi;
import 'package:omi/pages/capture/connect.dart';
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/pages/episodes/live_episode_page.dart';
import 'package:omi/pages/home/page.dart';
import 'package:omi/pages/paywall/paywall_router.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/pages/settings/settings_destinations.dart';
import 'package:omi/pages/settings/settings_search_index.dart';
import 'package:omi/pages/settings/usage_page.dart';
import 'package:omi/providers/appearance_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/env/env.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/services.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/other/temp.dart';

void main() {
  if (kDebugMode) {
    // Screenshots without the DEBUG ribbon (debug builds only; the app's own MaterialApp is untouched).
    WidgetsApp.debugAllowBannerOverride = false;
    _registerMuxHooks();
  }
  omi.main();
}

developer.ServiceExtensionResponse _ok(Map<String, Object?> body) =>
    developer.ServiceExtensionResponse.result(jsonEncode({'ok': true, ...body}));

developer.ServiceExtensionResponse _err(String message) =>
    developer.ServiceExtensionResponse.result(jsonEncode({'ok': false, 'error': message}));

BuildContext? get _ctx => globalNavigatorKey.currentContext;

String _routeName() {
  String top = '<none>';
  globalNavigatorKey.currentState?.popUntil((route) {
    top = route.settings.name ?? route.runtimeType.toString();
    return true;
  });
  return top;
}

void _register(String name, Future<developer.ServiceExtensionResponse> Function(Map<String, String> p) handler) {
  developer.registerExtension('ext.mux.$name', (method, params) async {
    try {
      return await handler(params);
    } catch (e) {
      return _err('$e');
    }
  });
}

void _registerMuxHooks() {
  _register('state', (p) async {
    final ctx = _ctx;
    final usage = ctx == null ? null : ctx.read<UsageProvider>();
    final convs = ctx == null ? null : ctx.read<ConversationProvider>().conversations;
    return _ok({
      'uid': SharedPreferencesUtil().uid,
      'onboarding_completed': SharedPreferencesUtil().onboardingCompleted,
      'route': ctx == null ? '<no ctx>' : _routeName(),
      'plan': usage?.subscription?.subscription.plan.wireName,
      'trial_eligible': usage?.subscription?.trialEligible,
      'conversations': convs?.length,
    });
  });

  // Local-dev custom-token sign-in (Auth emulator), then the real Home. `onboarded=0` keeps onboarding pending.
  _register('signIn', (p) async {
    final uid = p['uid'] ?? 'mux-user';
    final cred = await AuthService.instance.signInWithLocalDevToken(uid: uid);
    if (cred == null) return _err('no credential');
    if (p['onboarded'] != '0') {
      // An existing user on their own phone: onboarding done and the device-local AI consent already given.
      SharedPreferencesUtil().onboardingCompleted = true;
      SharedPreferencesUtil().aiConsentGiven = true;
      final ctx = _ctx;
      if (ctx != null && p['home'] != '0') routeToPage(ctx, const HomePageWrapper(), replace: true);
    }
    return _ok({'uid': cred.user?.uid});
  });

  _register('signOut', (p) async {
    await AuthService.instance.signOut();
    return _ok({});
  });

  // page = home | paywall (real PaywallRouter) | trial_paywall | plans (Plans & Billing sheet) | usage |
  //        upgrade (Settings > Upgrade row) | device (Settings > Device) | conversation (index=N, default 0) | live [load=1]
  _register('open', (p) async {
    final ctx = _ctx;
    if (ctx == null) return _err('no navigator context');
    switch (p['page']) {
      case 'home':
        routeToPage(ctx, const HomePageWrapper(), replace: true);
      case 'paywall':
        // openVariant completes when the page is closed; report as soon as it decided.
        final shown = await Future.any([
          PaywallRouter.openVariant(ctx, source: p['source'] ?? 'mux'),
          Future.delayed(const Duration(seconds: 3), () => true),
        ]);
        return _ok({'shown': shown});
      case 'trial_paywall':
        routeToPage(ctx, TrialPaywallPage(source: p['source'] ?? 'mux'));
      case 'plans':
        routeToPage(ctx, const UsagePage(showUpgradeDialog: true, paywallSource: 'mux', forceNativePaywall: true));
      case 'usage':
        routeToPage(ctx, const UsagePage());
      case 'connect':
        // The Connect (find devices) page, as Home's Connect pill opens it.
        routeToPage(ctx, const ConnectDevicePage());
      case 'upgrade':
        openSettingsDestination(ctx, SettingsDestination.upgrade);
      case 'device':
        // Settings > Device, as the Settings sheet's device row opens it.
        openSettingsDestination(ctx, SettingsDestination.device);
      case 'live':
        // The live capture page. load=1 first installs the server's in-progress conversation into the capture,
        // the way the app's in-progress read does (SYNTHETIC capture state: no audio flows on a simulator).
        if (p['load'] == '1') {
          final rows = await conversations_api.getConversations(limit: 1, statuses: [ConversationStatus.in_progress]);
          if (rows.isEmpty) return _err('no in-progress conversation');
          ctx.read<CaptureProvider>().applyInProgressConversation(rows.first);
        }
        routeToPage(ctx, const LiveEpisodePage(initialTab: LiveEpisodeTab.transcript));
      case 'conversation':
        final convs = ctx.read<ConversationProvider>().conversations;
        final i = int.tryParse(p['index'] ?? '0') ?? 0;
        if (convs.length <= i) return _err('only ${convs.length} conversations loaded');
        routeToPage(ctx, ConversationDetailPage(conversation: convs[i]));
      case 'sync':
        // Settings > Offline Sync. multi=1 opens the multi-file page (AutoSyncPage), multi=0 the classic SyncPage.
        if (p['multi'] != null) SharedPreferencesUtil().deviceSupportsMultiFileSync = p['multi'] == '1';
        openSettingsDestination(ctx, SettingsDestination.offlineSync);
      default:
        return _err('unknown page ${p['page']}');
    }
    return _ok({});
  });

  // SYNTHETIC upload cooldown, set with the same SyncRateLimiter calls the upload path makes on a server refusal.
  // reason = backendBusy (pacing, 503) | fairUse (429) | dispatchHold | clear; seconds = Retry-After (default 1800).
  _register('syncCooldown', (p) async {
    final limiter = SyncRateLimiter.instance;
    final seconds = int.tryParse(p['seconds'] ?? '');
    switch (p['reason'] ?? 'backendBusy') {
      case 'clear':
        limiter.clear();
      case 'dispatchHold':
        limiter.markDispatchHoldLimited(retryAfterSeconds: seconds);
      case 'fairUse':
        limiter.markLimited(retryAfterSeconds: seconds, reason: RateLimitReason.fairUse);
      case 'backendBusy':
        limiter.markLimited(retryAfterSeconds: seconds ?? 1800, reason: RateLimitReason.backendBusy);
      default:
        return _err('unknown reason ${p['reason']}');
    }
    return _ok({'reason': limiter.reason?.name, 'retry_after_s': limiter.activeRetryAfterSeconds});
  });

  // SYNTHETIC pending phone audio: writes `count` WAL files (filler bytes, not playable) into the app documents
  // folder and admits them through LocalWalSync.addExternalWal, the path pendant downloads take. Arm syncCooldown
  // first so nothing uploads. auto=0 turns Auto Sync off (the setting the Offline Sync card reads).
  _register('seedPhoneWal', (p) async {
    final count = int.tryParse(p['count'] ?? '1') ?? 1;
    final sync = _ctx?.read<SyncProvider>();
    if (p['auto'] != null) SharedPreferencesUtil().autoSyncOfflineRecordings = p['auto'] != '0';
    final phone = ServiceManager.instance().wal.getSyncs().phone as LocalWalSyncImpl;
    // ago = how many seconds before now the first seeded recording starts (default one hour).
    final start = DateTime.now().millisecondsSinceEpoch ~/ 1000 - (int.tryParse(p['ago'] ?? '') ?? 3600);
    for (var i = 0; i < count; i++) {
      final at = start + i * 120;
      final wal = Wal(
        timerStart: at,
        codec: BleAudioCodec.opus,
        seconds: 60,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        device: 'omi',
        filePath: 'audio_muxseed_$at.bin',
        ownerUid: SharedPreferencesUtil().uid,
        // session = the capture session the recordings belong to (uploads of one session go in one request).
        recordingSessionId: p['session'],
        // tries = failed upload attempts already recorded (SYNTHETIC: 1-2 is a recording due an automatic retry).
        retryCount: int.tryParse(p['tries'] ?? '') ?? 0,
      );
      // phoneOnly=1 keeps them on this phone (transcription mode on-device): a phone-only queue, not the cloud's.
      if (p['phoneOnly'] == '1') wal.onDeviceOnly = true;
      await File((await Wal.getFilePath(wal.filePath))!).writeAsBytes(List<int>.filled(16 * 1024, 7));
      await phone.addExternalWal(wal, admittedGeneration: phone.sessionGeneration);
    }
    // hold=1|0 marks every seeded recording as held for a manual upload (or releases it).
    if (p['hold'] != null) {
      for (final w in sync?.allWals ?? const <Wal>[]) {
        if (w.filePath?.startsWith('audio_muxseed_') ?? false) w.holdForUser = p['hold'] != '0';
      }
    }
    await sync?.refreshWals();
    return _ok({'seeded': count, 'pending': sync?.missingWals.length});
  });

  _register('back', (p) async {
    globalNavigatorKey.currentState?.maybePop();
    return _ok({});
  });

  // mode = light | dark | system
  _register('appearance', (p) async {
    final ctx = _ctx;
    if (ctx == null) return _err('no navigator context');
    final mode = switch (p['mode']) { 'dark' => ThemeMode.dark, 'light' => ThemeMode.light, _ => ThemeMode.system };
    await ctx.read<AppearanceProvider>().setMode(mode);
    return _ok({'mode': mode.name});
  });

  _register('refresh', (p) async {
    final ctx = _ctx;
    if (ctx == null) return _err('no navigator context');
    await ctx.read<UsageProvider>().fetchSubscription();
    return _ok({});
  });

  // Point the app at another API base (a local read-only front, a fixture server).
  _register('apiBase', (p) async {
    final url = p['url'];
    if (url == null || url.isEmpty) return _err('url required');
    // Persisted as the developer-settings backend URL: clients built at startup keep the base they were
    // given, so relaunch the app after this call.
    SharedPreferencesUtil().customBackendUrl = url;
    Env.overrideApiBaseUrl(url);
    return _ok({'api_base': Env.apiBaseUrl});
  });

  // Re-read the Home conversation list from the server, as a pull-to-refresh does.
  _register('refreshConversations', (p) async {
    final ctx = _ctx;
    if (ctx == null) return _err('no navigator context');
    await ctx.read<ConversationProvider>().forceRefreshConversations();
    return _ok({});
  });

  // Paired-device states. state = none | paired (saved Omi, not connected: the real state on a simulator, which
  // has no Bluetooth; relaunch to see the app's startup handling) | connected (SYNTHETIC: DeviceProvider is told the
  // saved Omi is connected, battery=N; renders connected UI only, no audio flows).
  // model = GATT model number (default 'Omi DevKit 2'; 'Omi CV 1' is the consumer pendant the device tour is for).
  // firmware = DIS firmware revision (default '3.0.15').
  // ble=<UUID> (opt-in): the saved Omi gets that id and a matching Bluetooth locator, as a really paired one has, so
  // the saved-pendant reconnect selects it. Without it the seed has no locator and the service never tries it.
  // notify=1 (with connected): also run the app's own on-connect callback, which Home registers for firmware
  // announcements and the first-run device tour (the call the real BLE connect path makes).
  _register('device', (p) async {
    final ctx = _ctx;
    final prefs = SharedPreferencesUtil();
    final dev = BtDevice(
      id: p['ble'] ?? 'MUX-OMI-0001',
      name: 'Omi',
      type: DeviceType.omi,
      rssi: -58,
      locator: p['ble'] == null ? null : DeviceLocator.bluetooth(deviceId: p['ble']!),
      modelNumber: p['model'] ?? 'Omi DevKit 2',
      firmwareRevision: p['firmware'] ?? '3.0.15',
      hardwareRevision: 'Seeed Xiao BLE Sense',
      manufacturerName: 'Based Hardware',
      serialNumber: 'MUX0001',
    );
    final dp = ctx?.read<DeviceProvider>();
    switch (p['state']) {
      case 'none':
        await prefs.saveString('btDevice', '');
        await prefs.saveStringList('btDevices', []);
        dp?.setIsConnected(false);
        await dp?.setConnectedDevice(null);
      case 'paired':
        // count=N: N saved Omis (the last one current), as for an owner who has paired several pendants.
        final count = int.tryParse(p['count'] ?? '') ?? 1;
        for (var i = count - 1; i >= 1; i--) {
          final hex = (0xA10000 + i * 0x1F3B).toRadixString(16).toUpperCase();
          await prefs.btDeviceSet(dev.copyWith(id: 'MUX-OMI-$hex'));
        }
        await prefs.btDeviceSet(dev);
        prefs.deviceName = 'Omi';
        dp?.setIsConnected(false);
      case 'connected':
        await prefs.btDeviceSet(dev);
        prefs.deviceName = 'Omi';
        if (dp == null) return _err('no DeviceProvider (app not on Home yet)');
        await dp.setConnectedDevice(dev);
        dp.batteryLevel = int.tryParse(p['battery'] ?? '') ?? 82;
        dp.setIsConnected(true);
        if (p['notify'] == '1') dp.onDeviceConnected?.call(dev);
      default:
        return _err('state must be none|paired|connected');
    }
    return _ok({'state': p['state']});
  });

  // Read-only: what the app's own saved-pendant reconnect targets, and its connection attempts this launch as the
  // service logged them (a spinner alone does not prove an attempt).
  _register('savedReconnect', (p) async {
    final attempts = [
      for (final entry in Logger.instance.talker.history)
        if ('${entry.message}'.startsWith('ensureConnection ')) '${entry.time.toIso8601String()} ${entry.message}',
    ];
    return _ok({
      'now': DateTime.now().toIso8601String(),
      'service_target': ServiceManager.instance().device.savedReconnect.target(),
      'attempts': attempts.length,
      'last': attempts.isEmpty ? null : attempts.last,
    });
  });

  // The app's own handling of a lost link (what a real disconnect runs), after `device state=connected`.
  _register('linkDown', (p) async {
    final dp = _ctx?.read<DeviceProvider>();
    if (dp == null) return _err('no DeviceProvider');
    dp.onDeviceDisconnected();
    return _ok({'paired_in_memory': dp.pairedDevice?.id, 'connected': dp.connectedDevice?.id});
  });

  // Drops the saved pendant from storage alone, as Remove From Omi does for one that is not connected: the
  // DeviceProvider is not told.
  _register('forgetSaved', (p) async {
    await SharedPreferencesUtil().btDeviceForget(SharedPreferencesUtil().btDevice.id);
    return _ok({});
  });

  // The app's own terminal session expiry (what a refused token runs).
  _register('expireSession', (p) async {
    await AuthService.instance
        .expireSession(const AuthSessionExpiredEvent(reason: AuthSessionExpirationReason.missingToken));
    return _ok({'uid': SharedPreferencesUtil().uid});
  });

  // SYNTHETIC transcript for the device tour's "Speak Into Your Omi" step: hands one segment to the tour through
  // the same DeviceOnboardingProvider.onTranscriptSegments seam the live capture socket feeds. No audio, no STT.
  _register('tourTranscript', (p) async {
    final ctx = _ctx;
    if (ctx == null) return _err('no navigator context');
    final tour = ctx.read<CaptureProvider>().deviceOnboardingProvider;
    if (tour == null || !tour.isOnboardingActive) return _err('no active device tour');
    // omi #26846 (2026-12-01) removed this seam from the tour; dynamic calls keep the entrypoint compiling on
    // worktrees from both sides of it. On a worktree without the seam the hook answers an error.
    final dynamic seam = tour;
    try {
      seam.onTranscriptSegments([
        TranscriptSegment(
            id: 'mux-tour-0',
            text: p['text'] ?? 'Remind me to call Sam tomorrow.',
            speaker: 'SPEAKER_00',
            isUser: true,
            personId: null,
            start: 0,
            end: 2.5,
            translations: []),
      ]);
      return _ok({'step': tour.currentStep, 'words': seam.wordCount, 'complete': seam.transcriptionComplete});
    } on NoSuchMethodError {
      return _err('this worktree has no tour transcript seam (removed by omi #26846)');
    }
  });

  // What the pendant's button and power would do in the device tour (nobody can press it remotely).
  _register('tourInput', (p) async {
    final tour = _ctx?.read<CaptureProvider>().deviceOnboardingProvider;
    if (tour == null || !tour.isOnboardingActive) return _err('no active device tour');
    switch (p['event']) {
      case 'press':
        tour.onButtonEvent(1);
      case 'double':
        tour.onButtonEvent(2);
      case 'answer':
        tour.onVoiceResponseReceived(p['text'] ?? 'You have one meeting tomorrow, at ten.', question: p['question']);
      case 'fail':
        tour.onVoiceQuestionFailed();
      case 'off':
        tour.onDeviceDisconnected();
      case 'on':
        tour.onDeviceReconnected();
      default:
        return _err('press|double|answer|fail|off|on');
    }
    return _ok({'step': tour.currentStep});
  });

  // Every on-screen Text/RichText with its global rect (logical points), for wait-for-text and tap-by-text.
  // `contains` filters (case-insensitive).
  _register('texts', (p) async {
    final needle = (p['contains'] ?? '').toLowerCase();
    final out = <Map<String, Object?>>[];
    void visit(Element e) {
      final w = e.widget;
      String? s;
      if (w is Text) {
        s = w.data ?? w.textSpan?.toPlainText();
      } else if (w is RichText) {
        s = w.text.toPlainText();
      }
      if (s != null && s.trim().isNotEmpty && (needle.isEmpty || s.toLowerCase().contains(needle))) {
        final ro = e.renderObject;
        if (ro is RenderBox && ro.attached && ro.hasSize) {
          final o = ro.localToGlobal(Offset.zero);
          out.add({'text': s, 'x': o.dx, 'y': o.dy, 'w': ro.size.width, 'h': ro.size.height});
        }
      }
      e.visitChildren(visit);
    }

    WidgetsBinding.instance.rootElement?.visitChildren(visit);
    return _ok({'texts': out.take(400).toList()});
  });

  // SYNTHETIC OS permission answer for Bluetooth (iOS `bluetooth`, Android `bluetoothScan`/`bluetoothConnect`): the
  // simulator always reports Bluetooth allowed (and its radio unsupported), so the denied states cannot be reached
  // through the real prompt. `bluetooth=denied|permanently_denied|granted` answers status reads and requests with
  // that status (a request never prompts); `bluetooth=os` restores the real plugin. Every other permission and
  // openAppSettings (iOS Settings opens for real) go to the real plugin.
  _register('permission', (p) async {
    final value = p['bluetooth'] ?? 'os';
    final status = switch (value) {
      'denied' => PermissionStatus.denied,
      'permanently_denied' => PermissionStatus.permanentlyDenied,
      'granted' => PermissionStatus.granted,
      'os' => null,
      _ => throw ArgumentError('bluetooth=denied|permanently_denied|granted|os'),
    };
    final current = PermissionHandlerPlatform.instance;
    final real = current is _MuxBluetoothPermissions ? current.real : current;
    PermissionHandlerPlatform.instance = status == null ? real : _MuxBluetoothPermissions(real, status);
    return _ok({'bluetooth': value});
  });
}

class _MuxBluetoothPermissions extends PermissionHandlerPlatform {
  _MuxBluetoothPermissions(this.real, this.status);
  final PermissionHandlerPlatform real;
  final PermissionStatus status;

  static bool _isBluetooth(Permission permission) =>
      permission == Permission.bluetooth ||
      permission == Permission.bluetoothScan ||
      permission == Permission.bluetoothConnect;

  @override
  Future<PermissionStatus> checkPermissionStatus(Permission permission) =>
      _isBluetooth(permission) ? Future.value(status) : real.checkPermissionStatus(permission);

  @override
  Future<Map<Permission, PermissionStatus>> requestPermissions(List<Permission> permissions) async {
    final others = permissions.where((permission) => !_isBluetooth(permission)).toList();
    return {
      if (others.isNotEmpty) ...await real.requestPermissions(others),
      for (final permission in permissions.where(_isBluetooth)) permission: status,
    };
  }

  @override
  Future<ServiceStatus> checkServiceStatus(Permission permission) => real.checkServiceStatus(permission);

  @override
  Future<bool> openAppSettings() => real.openAppSettings();

  @override
  Future<bool> shouldShowRequestPermissionRationale(Permission permission) =>
      real.shouldShowRequestPermissionRationale(permission);
}
