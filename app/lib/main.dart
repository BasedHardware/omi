// App bootstrap: main() wraps runApp in a staged _start() that falls back to
// BootRecoveryApp / StartupFailureApp instead of leaving a black screen.
//
// Launch must never wedge on the native storyboard -- a failed init step
// renders a retry surface rather than exiting -- and background entry points
// (Firebase messaging, on-device overflow) initialize only their own slice of
// the app instead of the full UI tree.
import 'package:omi/services/experiments/server_experiments.dart';
import 'package:omi/services/live_preview/live_preview_setup.dart';
import 'package:omi/services/app_update/patch_updates.dart';
import 'package:omi/services/on_device/on_device_background.dart';
import 'package:omi/services/onboarding_sync_runtime.dart';
import 'package:omi/env/physical_qualification.dart';
import 'dart:async';
import 'package:omi/services/telemetry/client_telemetry.dart';
import 'package:omi/services/telemetry/client_telemetry_flags.dart';
import 'package:omi/services/telemetry/client_telemetry_transport.dart';
import 'dart:ui';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:omi/services/dev_controls/semantic_controls.dart';
import 'package:marionette_flutter/marionette_flutter.dart';

import 'package:awesome_notifications/awesome_notifications.dart';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_crashlytics/firebase_crashlytics.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/services/bridges/ble_bridge.dart';
import 'package:omi/services/remote_copy/remote_copy_store.dart';
import 'package:omi/services/sync_health_watchdog.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/first_run_launch.dart';
import 'package:omi/utils/reliability_experiments.dart';
import 'package:omi/services/app_review_service.dart';
import 'package:omi/startup/launch_shell.dart';
import 'package:omi/services/account_cutover/account_cutover_runtime.dart';
import 'package:omi/widgets/bluetooth_guidance_listener.dart';
import 'package:flutter_foreground_task/flutter_foreground_task.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:opus_dart/opus_dart.dart';
import 'package:opus_flutter/opus_flutter.dart' as opus_flutter;
import 'package:provider/provider.dart';
import 'package:provider/single_child_widget.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:talker_flutter/talker_flutter.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/http/conversation_api_contract.dart';
import 'package:omi/backend/http/shared.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/coordinators/provider_capture_external_actions.dart';
import 'package:omi/core/app_shell.dart';
import 'package:omi/core/primary_language_sync.dart';
import 'package:omi/env/backend_url_override.dart';
import 'package:omi/env/dev_env.dart';
import 'package:omi/env/env.dart';
import 'package:omi/env/environment_profile.dart';
import 'package:omi/env/prod_env.dart';
import 'package:omi/firebase_options_local.dart' as local;
import 'package:omi/firebase_options_prod.dart' as prod;
import 'package:omi/flavors.dart';
import 'package:omi/startup_auth.dart';
import 'package:omi/startup_failure_app.dart';
import 'package:omi/startup_firebase.dart';
import 'package:omi/startup_routing.dart';
import 'package:omi/startup/boot_crash_handlers.dart';
import 'package:omi/startup/boot_journal.dart';
import 'package:omi/startup/boot_recovery.dart';
import 'package:omi/startup/boot_recovery_app.dart';
import 'package:omi/startup/local_dev_reachability.dart';
import 'package:omi/startup/single_start.dart';
import 'package:omi/startup/startup_error_router.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/home/widgets/page_rail_foot.dart';
import 'package:omi/pages/apps/providers/add_app_provider.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/payments/payment_method_provider.dart';
import 'package:omi/backend/http/action_items_api_contract.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/announcement_provider.dart';
import 'package:omi/mobile/mobile_app.dart' show MobileApp;
import 'package:omi/providers/appearance_provider.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/services/capture/capture_composition.dart';
import 'package:omi/services/siri_integration.dart';
import 'package:omi/services/capture/local_segment_store.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/conversation_task_presence_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/episode_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/folder_provider.dart';
import 'package:omi/providers/goals_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/messaging_channels_provider.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/providers/locale_provider.dart';
import 'package:omi/providers/mcp_provider.dart';
import 'package:omi/providers/memories_provider.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/providers/onboarding_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/providers/speaker_tag_prompts_provider.dart';
import 'package:omi/providers/review_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/task_integration_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/providers/voice_recorder_provider.dart';
import 'package:omi/providers/phone_call_provider.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/notifications.dart';
import 'package:omi/services/notifications/action_item_notification_handler.dart';
import 'package:omi/services/notifications/chat_answer_notification_handler.dart';
import 'package:omi/services/notifications/important_conversation_notification_handler.dart';
import 'package:omi/services/notifications/merge_notification_handler.dart';
import 'package:omi/services/devices/connectors/limitless_connection.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/sockets/listen_client_state.dart';
import 'package:omi/services/wals.dart';
import 'package:omi/utils/analytics/app_session_telemetry.dart';
import 'package:omi/utils/analytics/phone_battery_sample_telemetry.dart';
import 'package:omi/utils/analytics/mobile_performance_telemetry.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/debugging/crashlytics_manager.dart';
import 'package:omi/utils/debugging/non_fatal_reporter.dart';
import 'package:omi/utils/environment_detector.dart';
import 'package:omi/utils/analytics/rage_click_context_tracker.dart';
import 'package:omi/utils/analytics/session_replay.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/platform/platform_service.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/utils/notification_channel_strings.dart';
import 'package:omi/services/billing/superwall_session.dart';
import 'package:omi/services/experiments/adaptive_panes_gate.dart';
import 'package:omi/services/experiments/experimental_design.dart';

/// Firebase parameters for the current flavor, resolved identically in every engine.
FirebaseOptions _firebaseOptionsForFlavor() => Env.profile == AppEnvironmentProfile.localDev
    ? local.DefaultFirebaseOptions.currentPlatform
    : prod.DefaultFirebaseOptions.currentPlatform;

/// The single Firebase entry point for every Flutter engine in the app.
///
/// See [ensureFirebaseApp] for why `Firebase.apps.isEmpty` was never a valid
/// guard and why `[core/duplicate-app]` must not kill startup.
Future<FirebaseApp> _ensureFirebaseApp() {
  // Background engines can enter here without running the foreground startup.
  F.configureForStartup();
  final options = _firebaseOptionsForFlavor();
  return ensureFirebaseApp<FirebaseApp>(
    existingApp: () => Firebase.apps.isEmpty ? null : Firebase.app(),
    configuredProjectId: options.projectId,
    initializeApp: () => Firebase.initializeApp(options: options),
    projectIdOf: (app) => app.options.projectId,
    validateProject: (projectId) => Env.validateFirebaseProject(projectId: projectId),
  );
}

/// WorkManager's retained entry point uses exactly the UI Firebase profile.
@pragma('vm:entry-point')
Future<void> onDeviceOverflowBackground() => runOnDeviceBackground(initialize: () async {
      await _ensureFirebaseApp();
      initOpus(await opus_flutter.load());
    });

/// Background message handler for FCM data messages
@pragma('vm:entry-point')
Future<void> _firebaseMessagingBackgroundHandler(RemoteMessage message) async {
  // Same path as _init(). This runs in a SEPARATE Flutter engine and used to call
  // Firebase.initializeApp() with no arguments, so it could bring [DEFAULT] up
  // from the platform resources with parameters that differ from the ones the UI
  // engine uses. Now both engines resolve the parameters the same way.
  await _ensureFirebaseApp();
  await NotificationChannelStrings.loadAppLocale();

  await AwesomeNotifications().initialize(null, [
    NotificationChannel(
      channelKey: 'channel',
      channelName: NotificationChannelStrings.omiChannelName,
      channelDescription: NotificationChannelStrings.omiChannelDescription,
      ledColor: Colors.white,
    ),
  ]);

  final data = message.data;
  final messageType = data['type'];
  const channelKey = 'channel';

  if (await ActionItemNotificationHandler.dispatchBackgroundFcmData(data, channelKey)) return;

  if (messageType == 'merge_completed') {
    await MergeNotificationHandler.handleMergeCompleted(data, channelKey, isAppInForeground: false);
  } else if (messageType == 'important_conversation') {
    await ImportantConversationNotificationHandler.handleImportantConversation(
      data,
      channelKey,
      isAppInForeground: false,
    );
  } else if (ChatAnswerNotificationHandler.isChatAnswerData(data)) {
    // Click-to-talk / chat answers: local BigText + navigate_to (#4375).
    // Must live in this single background entrypoint — do not re-register a
    // second onBackgroundMessage handler from NotificationService.
    await ChatAnswerNotificationHandler.handle(data, channelKey, isAppInForeground: false);
  }
}

/// Set once each has run: Try Again re-runs [_init], and [initOpus] throws on a second call.
bool _serviceManagerInitialized = false;
bool _opusInitialized = false;

final _singleStart = SingleStart();

final StartupErrorRouter _startupErrorRouter = StartupErrorRouter(
  report: (error, stack, {required fatal, required origin}) {
    unawaited(_reportBootCrash('platform_error', error, stack, fatal: fatal, errorOrigin: origin));
  },
);

Future<void> _reportBootCrash(
  String kind,
  Object error,
  StackTrace? stack, {
  bool fatal = true,
  String errorOrigin = 'boot',
}) async {
  if (PhysicalQualification.enabled) return;
  unawaited(AppReviewService().recordBadExperience(AppReviewBadExperience.fatalError));
  try {
    await BootJournal.instance.record(kind, 'observed', error: error);
    final breadcrumbs = await BootJournal.instance.breadcrumbs();
    if (Firebase.apps.isEmpty) {
      debugPrint('Boot diagnostics: $breadcrumbs');
      return;
    }
    final crashlytics = FirebaseCrashlytics.instance;
    try {
      await crashlytics.log('boot_stages: $breadcrumbs');
    } catch (_) {
      // A breadcrumb transport failure must not suppress the crash report.
    }
    try {
      await crashlytics.setCustomKey('error_origin', errorOrigin);
    } catch (_) {}
    // FlutterErrorDetails can include widget diagnostics and user input.
    await crashlytics.recordError(crashDiagnostic(error), stack, fatal: fatal);
  } catch (_) {
    // Reporting must not recursively fail startup or the global error handler.
  }
}

Future _init() async {
  // Env. A rejected configuration cannot be fixed by retrying; the failure screen says so.
  try {
    if (F.env == Environment.prod) {
      Env.init(ProdEnv());
    } else {
      Env.init(DevEnv());
    }
    Env.validateProfilePairing();
    validateApplicationStartupRouting();
  } catch (error) {
    throw StartupConfigurationError(error);
  }
  await PhysicalQualification.startupStage('isolation', PhysicalQualification.install);

  FlutterForegroundTask.initCommunicationPort();

  LimitlessDeviceConnection.realtimeSuppressionPolicy = () => SharedPreferencesUtil().batchModeEnabled;

  // Firebase
  await PhysicalQualification.startupStage('firebase_init', _ensureFirebaseApp);

  if (!PhysicalQualification.enabled) {
    await BootCrashHandlers.install(
      initialize: CrashlyticsManager.init,
      flutterError: (details) {
        if (kDebugMode) FlutterError.presentError(details);
        if (PhysicalQualification.enabled) {
          unawaited(
            PhysicalQualification.runtimeEvent('flutter_error', error: details.exception, stack: details.stack),
          );
          return;
        }
        unawaited(
            _reportBootCrash('flutter_error', details.exception, details.stack, fatal: false, errorOrigin: 'flutter'));
        try {
          AnalyticsManager().recordProductError(ProductErrorKind.flutterFramework);
          final errorType = details.exception.runtimeType.toString();
          // Already reported above, so keep this one on the device.
          Logger.instance.talker.error(errorType, null, details.stack);
          DebugLogManager.logError(errorType, details.stack, 'FlutterError');
        } catch (_) {}
      },
      platformError: (error, stack) {
        if (PhysicalQualification.enabled) {
          unawaited(PhysicalQualification.runtimeEvent('platform_error', error: error, stack: stack));
        } else {
          _startupErrorRouter.handlePlatformError(error, stack);
          try {
            AnalyticsManager().recordProductError(ProductErrorKind.uncaughtDart);
          } catch (_) {}
        }
        return true;
      },
    );
  }

  if (Env.profile.usesFirebaseAuthEmulator) {
    await PhysicalQualification.startupStage(
      'auth_emulator',
      () => FirebaseAuth.instance.useAuthEmulator(Env.firebaseAuthEmulatorHost, Env.firebaseAuthEmulatorPort),
    );
  }

  await PhysicalQualification.startupStage('platform_services', PlatformManager.initializeServices);
  // Let the patch number reach the first session event without delaying startup.
  if (_patchesEnabled) unawaited(_preparedUpdates);
  await PhysicalQualification.startupStage('notification_locale', NotificationChannelStrings.loadAppLocale);
  await PhysicalQualification.startupStage('notification_service', NotificationService.instance.initialize);

  // Register FCM background message handler
  if (PlatformManager().isFCMSupported) {
    FirebaseMessaging.onBackgroundMessage(_firebaseMessagingBackgroundHandler);
  }

  await PhysicalQualification.startupStage('shared_preferences', SharedPreferencesUtil.init);
  unawaited(PlatformManager.instance.intercom.finishSignOut());
  // Before any capture reads it: the retired Transcribe Later opt-in is off from now on.
  SharedPreferencesUtil().retireTranscribeLater();
  // The saved Developer Settings choice now; the account's flag once analytics knows who this is.
  ExperimentalDesign.start();
  AdaptivePanesGate.start();
  OmiRailSpace.listenToSystem();
  // The saved copy overrides now; the account's payload once the flag snapshot answers.
  if (!PhysicalQualification.enabled) RemoteCopyStore.start();
  // Persisted override must be live before auth resolution and product traffic.
  BackendUrlOverride.restore(SharedPreferencesUtil().customBackendUrl);
  FirstRunLaunch.captureAtLaunch(onboardingCompleted: SharedPreferencesUtil().onboardingCompleted);
  // local_dev only, and only for a stack on another machine: wait for it before the first backend or
  // Auth-emulator request. On a fresh iPhone install iOS blocks those connections until Local Network
  // access is allowed, and a failed first account check or token refresh used to leave the app on an
  // error. Loopback (simulator, emulator, CI's acceptance APK) and every other build skip this.
  final localDevStack = localDevEndpointsToAwait(
    localDevBuild: kLocalDevProfileBuild,
    physicalQualification: PhysicalQualification.enabled,
    apiBaseUrl: Env.apiBaseUrl,
    authEmulatorHost: Env.profile.usesFirebaseAuthEmulator ? Env.firebaseAuthEmulatorHost : null,
    authEmulatorPort: Env.firebaseAuthEmulatorPort,
  );
  if (localDevStack.isNotEmpty) {
    await PhysicalQualification.startupStage(
      'local_dev_reachability',
      () => waitForLocalDevStack(endpoints: localDevStack, show: runApp),
    );
  }
  // The account this phone already knows waits for its checks on a screen, not on the launch image.
  // The app itself is still built only after them.
  final launch = LaunchWait();
  if (!PhysicalQualification.enabled &&
      AuthenticationProvider.isKnownAccount(FirebaseAuth.instance.currentUser) &&
      MobileApp.opensHome()) {
    final appearance = AppearanceProvider();
    final platformBrightness = WidgetsBinding.instance.platformDispatcher.platformBrightness;
    final brightness = resolveAppearanceBrightness(appearance.shown, platformBrightness);
    OmiColors.active = OmiColors.forBrightness(brightness, fresh: appearance.fresh);
    runApp(LaunchShell(
      wait: launch,
      themeMode: appearance.shown,
      fresh: appearance.fresh,
      locale: LocaleProvider.savedIn(await SharedPreferences.getInstance()),
    ));
    appearance.dispose();
  }
  // ConnectivityService snapshots its health-check URLs when ServiceManager
  // initializes, so initialize it only after restoring (or clearing) the
  // persisted override. This also makes release builds pin their flavor URL
  // before the first connectivity probe.
  if (!_serviceManagerInitialized) {
    if (!kIsWeb && defaultTargetPlatform == TargetPlatform.android) {
      // No limit: transcription that is running in the background finishes first.
      await const MethodChannel('com.omi/on_device').invokeMethod<void>('awaitBackgroundIdle');
    }
    await PhysicalQualification.startupStage(
        'service_manager_init', () => LaunchWait.step(() => ServiceManager.init()));
    _serviceManagerInitialized = true;
  }
  await PhysicalQualification.startupStage(
    'autoremove_default',
    () => LaunchWait.step(() async {
      await SharedPreferencesUtil().migrateAutoRemoveSyncedCopiesDefault();
      await SharedPreferencesUtil().migrateLocalAudioRetentionDefault();
    }),
  );
  OnboardingSyncRuntime.initialize();
  SiriIntegration.instance.installEvents();
  // The sync health watchdog's periodic loop: app bootstrap owns the timer
  // (DeviceProvider only wires its evaluation callback, so tests that
  // construct the provider directly never see a pending timer).
  SyncHealthWatchdog.instance.startWatchdog();

  // TestFlight remains a distribution/telemetry signal; production-family
  // builds always use the established production backend.
  if (F.env == Environment.prod) {
    Env.isTestFlight = await LaunchWait.step(EnvironmentDetector.isTestFlight);
  }

  if (PhysicalQualification.enabled) {
    final restored = FirebaseAuth.instance.currentUser;
    if (restored != null && restored.uid != PhysicalQualification.fixtureUid) {
      throw StateError('Physical qualification refuses a different persisted principal.');
    }
    if (restored == null) {
      await PhysicalQualification.startupStage(
        'fixture_signin',
        () => AuthService.instance.signInWithLocalDevToken(uid: PhysicalQualification.fixtureUid),
      );
    }
    SharedPreferencesUtil().onboardingCompleted = true;
  }

  final waiting = Stopwatch()..start();
  bool isAuth = await PhysicalQualification.startupStage(
    'resolve_auth',
    () => launch.run(() => resolveStartupAuth(() => AuthService.instance.getIdToken())),
  );
  if (isAuth) {
    OnboardingSyncRuntime.wake();
    final firebaseUser = FirebaseAuth.instance.currentUser;
    PlatformManager.instance.analytics.identify(
      authMethod:
          firebaseUser == null || firebaseUser.providerData.isEmpty ? null : firebaseUser.providerData.first.providerId,
      userCreatedAt: firebaseUser?.metadata.creationTime,
    );
    // Restore onboarding state from server if not already set locally
    // This handles the case where cached credentials are used on startup
    if (!SharedPreferencesUtil().onboardingCompleted) {
      await PhysicalQualification.startupStage(
        'restore_onboarding',
        () => launch.run(() => awaitStartupOnboardingRestore(
              AuthService.instance.restoreOnboardingState,
              timeout: startupTimeLeft(waiting),
            )),
      );
    }
    // Fail-closed cutover gate before product traffic / offline uploads.
    // Anonymous Firebase sessions are not cutover product owners.
    final bootstrapUser = FirebaseAuth.instance.currentUser;
    if (bootstrapUser != null && !bootstrapUser.isAnonymous) {
      await PhysicalQualification.startupStage(
        'bind_owner',
        // The wait has its own screen; a slow answer must not hold the start all the same.
        () => launch.run(() => AccountCutoverRuntime.instance
            .bindAuthenticatedOwner(bootstrapUser.uid, waitAtMost: startupTimeLeft(waiting))),
      );
    }
  }
  if (!_opusInitialized) {
    initOpus(await PhysicalQualification.startupStage<dynamic>(
        'opus_load', () => LaunchWait.step<dynamic>(opus_flutter.load)));
    _opusInitialized = true;
  }

  // Register native BLE bridge
  if (PhysicalQualification.enabled) {
    BleFlutterApi.setUp(BleBridge.instance);
    BleBridge.instance.stateRestoredCallback = (List<String> peripheralUuids) {
      Logger.debug('main: restored ${peripheralUuids.length} BLE peripherals');
    };
  } else {
    await PhysicalQualification.startupStage('ble_setup', () async {
      BleFlutterApi.setUp(BleBridge.instance);
      BleBridge.instance.stateRestoredCallback = (List<String> peripheralUuids) {
        Logger.debug('main: restored ${peripheralUuids.length} BLE peripherals');
      };
    });
  }
  if (PhysicalQualification.enabled) {
    await PhysicalQualification.startupStage('crash_reporter', CrashlyticsManager.init);
  }
  ServerExperiments.instance.refreshIfDue();
  if (isAuth) {
    PlatformManager.instance.crashReporter.identifyUser(SharedPreferencesUtil().uid);
  }
  if (!PhysicalQualification.enabled) {
    AnalyticsManager().bindIdentity(FirebaseAuth.instance.currentUser?.uid);
  } else {
    FlutterError.onError = (details) {
      unawaited(PhysicalQualification.runtimeEvent('flutter_error', error: details.exception, stack: details.stack));
    };
    PlatformDispatcher.instance.onError = (error, stack) {
      unawaited(PhysicalQualification.runtimeEvent('platform_error', error: error, stack: stack));
      return true;
    };
  }
  await PhysicalQualification.startupStage('service_manager_start', ServiceManager.instance().start);
  return;
}

/// Runs start-up and shows the app, or the failure screen (whose Try Again calls this again).
Future<void> _start({bool forceFull = false}) => _singleStart.run(() => _startOnce(forceFull: forceFull));

Future<void> _startOnce({required bool forceFull}) async {
  BootRecovery? recovery;
  try {
    if (!PhysicalQualification.enabled) _startupErrorRouter.beginStartup();
    try {
      F.configureForStartup();
    } on StateError catch (error) {
      throw StartupConfigurationError(error);
    }
    // The seeded journey VM service extensions are only installed for eligible
    // local-dev builds, after the build flavor has been validated.
    if (kDebugMode) SemanticControls.instance.installIfEligible();
    if (!PhysicalQualification.enabled) {
      recovery = BootRecovery(await SharedPreferences.getInstance());
      await recovery.countInterruptedBoot(BootJournal.instance);
      await BootJournal.instance.record('boot', 'begin');
      await recovery.recordSchemaUpgradeIfNeeded(BootJournal.instance);
      BootRecovery.safeModeActive = !forceFull && recovery.shouldRecover;
      if (BootRecovery.safeModeActive) {
        await BootJournal.instance.record('safe_boot', 'begin');
        await BootJournal.instance.record('full_startup', 'paused');
        await recovery.recoveryEntered(recovery.failingStage);
        await BootJournal.instance.record('safe_boot', 'completed');
        await BootJournal.instance.record('boot', 'completed');
        runApp(BootRecoveryApp(onRetry: () => _start(forceFull: true)));
        return;
      }
    }
    await _init();
    if (!PhysicalQualification.enabled) {
      await recovery!.fullBootSucceeded();
      await BootJournal.instance.record('boot', 'completed');
      await recovery.reportRecovery(
        (stage) => AnalyticsManager().track('Mobile Recovery Mode Entered', properties: {'stage': stage}),
      );
    }
  } catch (error, stack) {
    if (!PhysicalQualification.enabled) await BootJournal.instance.record('boot', 'interrupted');
    if (PhysicalQualification.enabled) {
      unawaited(PhysicalQualification.runtimeEvent('startup_error', error: error, stack: stack));
    }
    // Startup failed before the first frame. Without this the launch
    // storyboard stays on screen forever: runApp() is never reached, and the
    // zone handler below only calls debugPrint, which goes nowhere in
    // profile/release builds. A misconfigured OMI_API_BASE_URL cost about a
    // day of investigation for exactly this reason — the app looked hung
    // when it had in fact thrown a precise, actionable StateError.
    if (!PhysicalQualification.enabled) unawaited(_reportBootCrash('startup_error', error, stack));
    if (!PhysicalQualification.enabled) {
      try {
        AnalyticsManager().recordProductError(ProductErrorKind.startup);
      } catch (_) {}
    }
    if (!PhysicalQualification.enabled && BootRecovery.countsFailure(error)) {
      try {
        recovery ??= BootRecovery(await SharedPreferences.getInstance());
        final stage = BootJournal.instance.failureStage;
        final failures = await recovery.failed(stage);
        if (failures >= 3 && !BootRecovery.safeModeActive) {
          BootRecovery.safeModeActive = true;
          await BootJournal.instance.record('safe_boot', 'begin');
          await BootJournal.instance.record('full_startup', 'paused');
          await recovery.recoveryEntered(stage);
          await BootJournal.instance.record('safe_boot', 'completed');
          await BootJournal.instance.record('boot', 'completed');
          runApp(BootRecoveryApp(onRetry: () => _start(forceFull: true)));
          return;
        }
        if (BootRecovery.safeModeActive) {
          await BootJournal.instance.record('safe_boot', 'failed', error: error);
          runApp(BootRecoveryApp(onRetry: () => _start(forceFull: true)));
          return;
        }
      } catch (recoveryError) {
        await BootJournal.instance.record('safe_boot', 'failed', error: recoveryError);
      }
    }
    runApp(StartupFailureApp(error: error, stack: stack, onRetry: () => _start(forceFull: true)));
    return;
  }
  if (PhysicalQualification.enabled) {
    unawaited(PhysicalQualification.runtimeEvent('run_app_scheduled'));
    WidgetsBinding.instance.addPostFrameCallback((_) {
      unawaited(PhysicalQualification.runtimeEvent('first_frame_callback'));
    });
  }
  if (!PhysicalQualification.enabled) _startupErrorRouter.completeStartup();
  runApp(const MyApp());
  unawaited(SiriIntegration.instance.deliverPendingRoute());
  if (PhysicalQualification.enabled) unawaited(PhysicalQualification.runtimeEvent('run_app_returned'));
}

void main() {
  runZonedGuarded(
    () async {
      // Ensure
      if (kDebugMode) {
        MarionetteBinding.ensureInitialized();
      } else {
        WidgetsFlutterBinding.ensureInitialized();
      }
      // Before any capture/WAL service exists. Never throws; with no selection
      // file and no build-time selection every experiment is off.
      await ReliabilityExperiments.load();
      await _start();
    },
    (error, stack) {
      if (PhysicalQualification.enabled) {
        unawaited(PhysicalQualification.runtimeEvent('zone_error', error: error, stack: stack));
      } else {
        _startupErrorRouter.handleZoneError(error, stack);
        try {
          debugPrint('Uncaught error: ${error.runtimeType}\n$stack');
          AnalyticsManager().recordProductError(ProductErrorKind.uncaughtDart);
        } catch (_) {}
      }
    },
  );
}

const _patchesEnabled = kReleaseMode && bool.fromEnvironment('OMI_SHOREBIRD') && !PhysicalQualification.enabled;

final _preparedUpdates = PatchUpdates.prepare(
  onRunningPatch: (number) {
    AnalyticsManager().setRunningPatch(number);
    CrashlyticsManager.instance.setUserAttribute('shorebird_patch', '$number');
    Logger.debug('Running Shorebird patch $number');
  },
  onError: (error) => Logger.warning('Patch check failed: ${error.runtimeType}'),
);

/// Let the restore finish in the background once the shared startup budget runs out.
@visibleForTesting
Future<void> awaitStartupOnboardingRestore(Future<bool> Function() restore, {required Duration timeout}) async {
  if (timeout <= Duration.zero) {
    unawaited(restore());
    return;
  }
  try {
    await restore().timeout(timeout);
  } on TimeoutException {
    debugPrint('Startup onboarding restore timed out');
  }
}

/// The account check when the app comes back on screen. It replaces one that is still running, so it needs the same
/// limit: without it, coming back during a slow start keeps Home closed until the request gives up.
@visibleForTesting
Future<void> checkAccountOnReturn(String? uid) =>
    AccountCutoverRuntime.instance.bindAuthenticatedOwner(uid, waitAtMost: startupAuthTimeout);

class MyApp extends StatefulWidget {
  const MyApp({super.key});

  @override
  State<MyApp> createState() => _MyAppState();

  static _MyAppState of(BuildContext context) => context.findAncestorStateOfType<_MyAppState>()!;

  // The navigator key is necessary to navigate using static methods
  // Delegates to the extracted globalNavigatorKey so files don't need to import main.dart
  static GlobalKey<NavigatorState> get navigatorKey => globalNavigatorKey;
}

class _MyAppState extends State<MyApp> with WidgetsBindingObserver {
  Timer? _deviceSignalHeartbeat;
  PatchUpdates? _patchUpdates;
  final AppSessionTelemetry _appSessionTelemetry = AppSessionTelemetry();
  late final PhoneBatterySampleTelemetry _phoneBatteryTelemetry = PhoneBatterySampleTelemetry(
    captureContext: () {
      final context = globalNavigatorKey.currentContext;
      if (context == null) return (source: 'unknown', mode: 'unknown');
      final capture = context.read<CaptureProvider>();
      if (capture.isPendantBatchRecording) return (source: 'pendant', mode: 'batch');
      final source = capture.liveCaptureSource;
      if (source == null) return (source: 'none', mode: 'none');
      if (source == 'apple_watch') return (source: 'watch', mode: 'live');
      if (source == 'omi' || source == 'friend') return (source: 'pendant', mode: 'live');
      return (source: 'other', mode: 'live');
    },
  );
  late final MobilePerformanceTelemetry _performanceTelemetry = MobilePerformanceTelemetry(
    emit: (name, properties) {
      DebugLogManager.logEvent('mobile_render_diagnostic', {
        for (final entry in properties.entries) entry.key: entry.value,
      });
    },
    identityEpoch: () => AnalyticsManager.identityEpoch,
    diagnosticsEnabled: () => SharedPreferencesUtil().devLogsToFileEnabled,
  );
  final ScreenContextObserver _screenContext = ScreenContextObserver();
  final OmiPanesController _panes = OmiPanesController();

  @override
  void initState() {
    unawaited(LivePreviewSetup.instance.resumePendingAsset());
    NotificationUtil.initializeNotificationsEventListeners();
    NotificationUtil.initializeIsolateReceivePort();
    WidgetsBinding.instance.addObserver(this);
    // From launch on, before any listen socket opens: Home may never mount on a background launch.
    ListenClientState.instance.onLifecycle(WidgetsBinding.instance.lifecycleState);
    if (!PhysicalQualification.enabled) {
      _appSessionTelemetry.recordColdStart(
        firstFrameMs: !kIsWeb && defaultTargetPlatform == TargetPlatform.iOS && AnalyticsManager.trackingEnabled
            ? AppSessionTelemetry.iosFirstFrameMs()
            : null,
      );
      if (_patchesEnabled) {
        WidgetsBinding.instance.addPostFrameCallback((_) async {
          final updates = await _preparedUpdates;
          if (!mounted) return;
          _patchUpdates = updates;
          if (WidgetsBinding.instance.lifecycleState == AppLifecycleState.resumed) updates?.resume();
        });
      }
      _performanceTelemetry.attach();
      unawaited(_phoneBatteryTelemetry.start());
      PlatformManager.instance.analytics.recordTelemetryHealth();
      if (ClientTelemetryFlags.migrationEnabled) {
        installClientTelemetryTransport();
        _startDeviceSignalHeartbeat();
      }
    }
    if (SharedPreferencesUtil().devLogsToFileEnabled) {
      DebugLogManager.setEnabled(true);
    }

    super.initState();
  }

  @override
  void dispose() {
    _patchUpdates?.pause();
    _stopDeviceSignalHeartbeat();
    WidgetsBinding.instance.removeObserver(this);
    if (!PhysicalQualification.enabled) _performanceTelemetry.dispose();
    _phoneBatteryTelemetry.dispose();
    super.dispose();
  }

  @override
  void didChangePlatformBrightness() {
    setState(() {});
  }

  void _deinit() {
    unawaited(OnboardingSyncRuntime.dispose());
    Logger.debug("App > _deinit");
    unawaited(ServiceManager.instance().deinit().catchError((Object error) {
      Logger.error('App service shutdown failed: ${error.runtimeType}');
    }));
    ApiClient.dispose();
  }

  Future<void> _refreshAccountCutoverThenWakeUploads() async {
    if (!AuthService.instance.isSignedIn()) {
      await AccountCutoverRuntime.instance.bindAuthenticatedOwner(null);
      return;
    }
    // Apply fresh cutover control before waking WAL recovery so a stale
    // legacy/allow projection cannot admit one offline upload.
    final resumeUser = FirebaseAuth.instance.currentUser;
    final resumeOwner = (resumeUser != null && !resumeUser.isAnonymous) ? resumeUser.uid : null;
    await checkAccountOnReturn(resumeOwner);
    SyncReconciler.instance.onForeground();
    unawaited(SyncUploadGate.instance.reconcileFairUseStatus());
  }

  void _startDeviceSignalHeartbeat() {
    if (!ClientTelemetryFlags.migrationEnabled) return;
    void report() {
      if (AnalyticsManager.deviceSignalTrackingEnabled) ClientTelemetry.instance.observeDeviceHeartbeat();
    }

    report();
    _deviceSignalHeartbeat ??= Timer.periodic(const Duration(minutes: 5), (_) => report());
  }

  void _stopDeviceSignalHeartbeat() {
    _deviceSignalHeartbeat?.cancel();
    _deviceSignalHeartbeat = null;
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    super.didChangeAppLifecycleState(state);
    ListenClientState.instance.onLifecycle(state);

    if (state == AppLifecycleState.resumed) {
      ServerExperiments.instance.refreshIfDue();
      _patchUpdates?.resume();
      if (!PhysicalQualification.enabled) _startDeviceSignalHeartbeat();
      OnboardingSyncRuntime.setActive(true);
      unawaited(LivePreviewSetup.instance.resumePendingAsset());
      if (!PhysicalQualification.enabled) {
        _appSessionTelemetry.recordResumed();
        _performanceTelemetry.onLifecycleState(state);
        PlatformManager.instance.analytics.recordTelemetryHealth();
      }
      unawaited(_refreshAccountCutoverThenWakeUploads());
    } else if (state == AppLifecycleState.inactive || state == AppLifecycleState.hidden) {
      _patchUpdates?.pause();
      // Dart timers are throttled before `paused` arrives, so the lag
      // watchdog must already be stopped here or the background gap reads as
      // UI stalls on the last visible surface.
      if (!PhysicalQualification.enabled) {
        _performanceTelemetry.onLifecycleState(state);
      }
    } else if (state == AppLifecycleState.paused) {
      _patchUpdates?.pause();
      _stopDeviceSignalHeartbeat();
      OnboardingSyncRuntime.setActive(false);
      ClientTelemetry.instance.onBackground();
      if (!PhysicalQualification.enabled) {
        _appSessionTelemetry.recordBackgrounded();
        _performanceTelemetry.onLifecycleState(state);
      }
      SyncReconciler.instance.onBackground();
      _onAppPaused();
    } else if (state == AppLifecycleState.detached) {
      _patchUpdates?.pause();
      _stopDeviceSignalHeartbeat();
      ClientTelemetry.instance.onBackground();
      _deinit();
    }
  }

  void _onAppPaused() {
    imageCache.clear();
    imageCache.clearLiveImages();
  }

  @override
  Widget build(BuildContext context) {
    return MultiProvider(
      providers: appProviders(),
      builder: (context, child) {
        final appearance = context.watch<AppearanceProvider>();
        final mode = appearance.shown;
        final platformBrightness = WidgetsBinding.instance.platformDispatcher.platformBrightness;
        final brightness = resolveAppearanceBrightness(mode, platformBrightness);
        OmiColors.active = OmiColors.forBrightness(brightness, fresh: appearance.fresh);
        return WithForegroundTask(
          child: MaterialApp(
            debugShowCheckedModeBanner: F.env == Environment.dev,
            title: F.title,
            navigatorKey: MyApp.navigatorKey,
            navigatorObservers: [if (!PhysicalQualification.enabled) _performanceTelemetry, _screenContext, _panes],
            locale: context.watch<LocaleProvider>().locale,
            localizationsDelegates: const [
              RemoteCopyLocalizationsDelegate(),
              GlobalMaterialLocalizations.delegate,
              GlobalWidgetsLocalizations.delegate,
              GlobalCupertinoLocalizations.delegate,
            ],
            supportedLocales: AppLocalizations.supportedLocales,
            theme: buildOmiTheme(brightness: Brightness.light, fresh: appearance.fresh),
            darkTheme: buildOmiTheme(brightness: Brightness.dark),
            themeMode: mode,
            builder: (context, child) {
              syncIntlDefaultLocale(Localizations.localeOf(context));
              ErrorWidget.builder = (errorDetails) {
                return CustomErrorWidget(errorMessage: errorDetails.exceptionAsString());
              };
              final content = AnnotatedRegion<SystemUiOverlayStyle>(
                value: brightness == Brightness.dark
                    ? SystemUiOverlayStyle.light
                    : appearance.fresh
                        ? OmiFresh.systemBars
                        : SystemUiOverlayStyle.dark,
                child: OmiPanes(
                  controller: _panes,
                  enabled: AdaptivePanesGate.enabled,
                  railFoot: pageRailFoot,
                  child: KeyedSubtree(key: ValueKey(OmiColors.active), child: child!),
                ),
              );
              final guidedContent = BluetoothGuidanceListener(child: content);
              return PrimaryLanguageSync(
                child: ExperimentalDesignScope(
                  child: SessionReplayScope(
                    child: PlatformService.isIOS && Env.posthogApiKey != null
                        ? RageClickContextTracker(child: guidedContent)
                        : guidedContent,
                  ),
                ),
              );
            },
            // The first route is one of ours, not `home:`, so Home can stand beside another page.
            onGenerateRoute: (settings) => settings.name == Navigator.defaultRouteName
                ? omiPageRoute<void>(
                    settings: settings,
                    builder: (_) => TalkerWrapper(
                      talker: Logger.instance.talker,
                      options: const TalkerWrapperOptions(enableErrorAlerts: false, enableExceptionAlerts: false),
                      child: const AppShell(),
                    ),
                  )
                : null,
          ),
        );
      },
    );
  }
}

/// Only device services, authentication and providers with explicit retirement
/// belong above the account boundary. Keep account data in [AccountProviders].
List<SingleChildWidget> appProviders() => [
      ListenableProvider(create: (context) => ConnectivityProvider()),
      ChangeNotifierProvider(create: (context) => AuthenticationProvider()),
      ChangeNotifierProvider(create: (context) => createProductionConversationProvider()),
      // Recordings and conversations (v3): the conversation in progress and the finish row.
      ChangeNotifierProvider(create: (context) => ConversationsV3Provider()),
      ListenableProvider(create: (context) => AppProvider()),
      ChangeNotifierProvider(create: (context) => PeopleProvider()),
      // Live episodes overlay; reads the server capability on first use (Home's live row). Silent
      // for a v3 account, which has no episodes.
      ChangeNotifierProvider(
        create: (context) {
          final v3 = context.read<ConversationsV3Provider>();
          return EpisodeProvider()..suppressed = (() => v3.suppressesLegacy);
        },
      ),
      ChangeNotifierProvider(
        create: (context) {
          final usage = UsageProvider();
          // Superwall follows the account and its plan; only for accounts its flag enrolls.
          SuperwallSession.start(usage);
          return usage;
        },
      ),
      ChangeNotifierProxyProvider<AppProvider, MessageProvider>(
        create: (context) => MessageProvider(),
        update: (BuildContext context, value, MessageProvider? previous) =>
            (previous?..updateAppProvider(value)) ?? MessageProvider(),
      ),
      ChangeNotifierProxyProvider5<ConversationProvider, MessageProvider, PeopleProvider, UsageProvider,
          EpisodeProvider, CaptureProvider>(
        create: (context) => composeProductionCaptureProvider(localSegmentStore: LocalSegmentStore.appSupport()),
        update: (BuildContext context, conversation, message, people, usage, episodes, CaptureProvider? previous) {
          final externalActions = ProviderCaptureExternalActions(
            conversationProvider: conversation,
            messageProvider: message,
            peopleProvider: people,
            usageProvider: usage,
            episodeProvider: episodes,
            conversationsV3: context.read<ConversationsV3Provider>(),
          );
          return (previous?..updateExternalActions(externalActions)) ??
              composeProductionCaptureProvider(
                externalActions: externalActions,
                localSegmentStore: LocalSegmentStore.appSupport(),
              );
        },
      ),
      ChangeNotifierProxyProvider<ConversationProvider, LocalRecordingsProvider>(
        create: (context) => LocalRecordingsProvider(),
        update: (BuildContext context, conversation, LocalRecordingsProvider? previous) =>
            (previous?..setConversationProvider(conversation)) ?? LocalRecordingsProvider(),
      ),
      ChangeNotifierProxyProvider2<CaptureProvider, LocalRecordingsProvider, DeviceProvider>(
        create: (context) => DeviceProvider()..nativeLink.bindAppLifecycle(),
        update: (BuildContext context, captureProvider, localRecordings, DeviceProvider? previous) =>
            (previous?..setProviders(captureProvider, localRecordings)) ??
            (DeviceProvider()..nativeLink.bindAppLifecycle()),
      ),
      ChangeNotifierProxyProvider<DeviceProvider, OnboardingProvider>(
        create: (context) => OnboardingProvider(),
        update: (BuildContext context, value, OnboardingProvider? previous) =>
            (previous?..setDeviceProvider(value)) ?? OnboardingProvider(),
      ),
      ChangeNotifierProvider(lazy: true, create: (context) => createProductionActionItemsProvider()),
      ChangeNotifierProvider(create: (context) {
        final sync = SyncProvider();
        context.read<UsageProvider>().onUpgradeMinutes = sync.uploadLinkedAudioAfterUpgrade;
        return sync;
      }),
      ChangeNotifierProvider(lazy: true, create: (context) => TaskIntegrationProvider()),
      ChangeNotifierProvider(lazy: true, create: (context) => IntegrationProvider()),
      ChangeNotifierProvider(create: (context) => VoiceRecorderProvider()..checkPendingRecording()),
      ChangeNotifierProvider(create: (context) => LocaleProvider()),
      ChangeNotifierProvider(create: (context) => AppearanceProvider()),
      ChangeNotifierProvider(lazy: true, create: (context) => PhoneCallProvider()),
      const AccountProviders(),
    ];

/// A new tree also drops fields added later and never creates unused lazy
/// providers just to clear them. Capture and its dependencies stay mounted
/// above this tree until the last accepted audio has been sealed.
class AccountProviders extends SingleChildStatelessWidget {
  const AccountProviders({super.key, super.child});

  @override
  Widget buildWithChild(BuildContext context, Widget? child) {
    final generation = context.select<AuthenticationProvider, int?>((auth) => auth.accountGeneration);
    if (generation == null) return const SizedBox.shrink();
    return MultiProvider(
      key: ValueKey(generation),
      providers: [
        ChangeNotifierProvider(create: (context) => SpeakerTagPromptsProvider()),
        ChangeNotifierProvider(create: (context) => ReviewProvider()),
        ChangeNotifierProvider(create: (context) => HomeProvider()),
        ChangeNotifierProxyProvider2<AppProvider, ConversationProvider, ConversationDetailProvider>(
          create: (context) => ConversationDetailProvider(),
          update: (BuildContext context, app, conversation, ConversationDetailProvider? previous) =>
              (previous?..setProviders(app, conversation)) ?? ConversationDetailProvider(),
        ),
        ChangeNotifierProxyProvider<AppProvider, AddAppProvider>(
          create: (context) => AddAppProvider(),
          update: (BuildContext context, value, AddAppProvider? previous) =>
              (previous?..setAppProvider(value)) ?? AddAppProvider(),
        ),
        ChangeNotifierProxyProvider<ConnectivityProvider, MemoriesProvider>(
          create: (context) => MemoriesProvider(),
          update: (context, connectivity, previous) =>
              (previous?..setConnectivityProvider(connectivity)) ?? MemoriesProvider(),
        ),
        ChangeNotifierProvider(create: (context) => UserProvider()),
        ChangeNotifierProxyProvider2<ConversationProvider, ActionItemsProvider, ConversationTaskPresenceProvider>(
          create: (_) => ConversationTaskPresenceProvider(),
          update: (_, conversations, tasks, previous) => previous!..bind(conversations, tasks),
        ),
        ChangeNotifierProvider(lazy: true, create: (context) => GoalsProvider()..init()),
        ChangeNotifierProvider(lazy: true, create: (context) => MessagingChannelsProvider()),
        ChangeNotifierProvider(lazy: true, create: (context) => FolderProvider()),
        ChangeNotifierProvider(lazy: true, create: (context) => McpProvider()),
        ChangeNotifierProvider(lazy: true, create: (context) => PaymentMethodProvider()),
        ChangeNotifierProvider(create: (context) => AnnouncementProvider()),
      ],
      child: child,
    );
  }
}

class CustomErrorWidget extends StatelessWidget {
  final String errorMessage;

  const CustomErrorWidget({super.key, required this.errorMessage});

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: Center(
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            const Icon(Icons.error_outline, color: Colors.red, size: 50.0),
            const SizedBox(height: 10.0),
            Text(
              context.l10n.somethingWentWrong,
              textAlign: TextAlign.center,
              style: const TextStyle(fontSize: 18.0, fontWeight: FontWeight.bold),
            ),
            const SizedBox(height: 10.0),
            Container(
              padding: const EdgeInsets.all(10),
              margin: const EdgeInsets.all(16),
              height: 200,
              decoration: BoxDecoration(
                color: const Color.fromARGB(255, 63, 63, 63),
                borderRadius: BorderRadius.circular(10),
              ),
              child: Text(errorMessage, textAlign: TextAlign.start, style: const TextStyle(fontSize: 16.0)),
            ),
            const SizedBox(height: 10.0),
            SizedBox(
              width: 210,
              child: ElevatedButton(
                style: ElevatedButton.styleFrom(backgroundColor: Colors.red),
                onPressed: () {
                  Clipboard.setData(ClipboardData(text: errorMessage));
                  ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(context.l10n.errorCopied)));
                },
                child: Row(
                  mainAxisAlignment: MainAxisAlignment.center,
                  crossAxisAlignment: CrossAxisAlignment.center,
                  children: [
                    Text(context.l10n.copyErrorMessage),
                    const SizedBox(width: 10),
                    const Icon(Icons.copy_rounded),
                  ],
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}
