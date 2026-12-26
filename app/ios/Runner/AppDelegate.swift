import UIKit
import Flutter
import UserNotifications
import app_links
import WatchConnectivity
import AVFoundation
import FirebaseAuth
import FirebaseCore
import Speech
import WidgetKit
import BackgroundTasks
import flutter_background_service_ios
#if canImport(klaviyo_flutter_sdk)
import klaviyo_flutter_sdk
#endif
import Darwin
import os

extension FlutterError: Error {}
// MARK: - Quick Actions Icon Patcher

/// Observes UIApplication.shortcutItems via KVO and replaces template-image icons
/// (set by the quick_actions Flutter plugin) with native SF Symbol icons.
final class QuickActionsIconPatcher: NSObject {

    static let shared = QuickActionsIconPatcher()
    private var isObserving = false

    private let symbolMap: [String: String] = [
        "add_task":        "checkmark.circle.fill",
        "ask_omi":         "message.fill",
        "voice_mode":      "waveform",
        "mute":            "mic.slash.fill",
        "unmute":          "mic.fill",
        "connect_device":  "cable.connector.horizontal",
        "device_settings": "slider.horizontal.3",
    ]

    func startObserving() {
        guard !isObserving else { return }
        UIApplication.shared.addObserver(
            self,
            forKeyPath: #keyPath(UIApplication.shortcutItems),
            options: [.new],
            context: nil
        )
        isObserving = true
    }

    func stopObserving() {
        guard isObserving else { return }
        UIApplication.shared.removeObserver(self, forKeyPath: #keyPath(UIApplication.shortcutItems))
        isObserving = false
    }

    override func observeValue(
        forKeyPath keyPath: String?,
        of object: Any?,
        change: [NSKeyValueChangeKey: Any]?,
        context: UnsafeMutableRawPointer?
    ) {
        guard keyPath == #keyPath(UIApplication.shortcutItems) else { return }
        DispatchQueue.main.async { self.patchIcons() }
    }

    private func patchIcons() {
        guard let items = UIApplication.shared.shortcutItems, !items.isEmpty else { return }

        let patched = items.map { item -> UIApplicationShortcutItem in
            guard let symbol = symbolMap[item.type] else { return item }
            let icon = UIApplicationShortcutIcon(systemImageName: symbol)
            return UIApplicationShortcutItem(
                type: item.type,
                localizedTitle: item.localizedTitle,
                localizedSubtitle: item.localizedSubtitle,
                icon: icon,
                userInfo: item.userInfo
            )
        }

        // Stop observing before setting to avoid infinite KVO loop.
        stopObserving()
        UIApplication.shared.shortcutItems = patched
        startObserving()
    }

    deinit { stopObserving() }
}

@main
@objc class AppDelegate: FlutterAppDelegate, FlutterImplicitEngineDelegate {
  private var liveActivityManager: Any?
  private static let unusedForegroundTaskRefreshIdentifier = "com.pravera.flutter_foreground_task.refresh"
  private var methodChannel: FlutterMethodChannel?
  private var capturePolicyChannel: FlutterMethodChannel?
  private var phoneBatteryChannel: FlutterMethodChannel?
  private var phoneBatteryState: UIDevice.BatteryState = .unknown
  private var syncTransferChannel: FlutterMethodChannel?
  private var ttsMp3DecoderChannel: FlutterMethodChannel?
  private var ttsPcmPlayerChannel: FlutterMethodChannel?
  private let ttsPcmPlayer = TtsPcmPlayer()
  private var syncTransferBackgroundTask: UIBackgroundTaskIdentifier = .invalid
  private lazy var syncTransferLease = SyncTransferBackgroundLease(
      begin: { [weak self] expirationHandler in
          guard let self else { return false }
          self.syncTransferBackgroundTask = UIApplication.shared.beginBackgroundTask(
              withName: "omi-live-capture-wal-drain",
              expirationHandler: expirationHandler
          )
          return self.syncTransferBackgroundTask != .invalid
      },
      end: { [weak self] in
          self?.endNativeSyncTransferBackgroundTask()
      },
      notifyExpired: { [weak self] reason in
          self?.syncTransferChannel?.invokeMethod("expired", arguments: ["reason": reason])
      }
  )
  private var appleRemindersChannel: FlutterMethodChannel?
  private var appleHealthChannel: FlutterMethodChannel?
  private let appleRemindersService = AppleRemindersService()
  private let appleHealthService = AppleHealthService()
  private var deviceCalendarChannel: FlutterMethodChannel?
  private let deviceCalendarService = DeviceCalendarService()
  private var deviceToolsChannel: FlutterMethodChannel?
  private var chatVideoSampler: ChatVideoSampler?
  private var livePreviewPlugin: LivePreviewPlugin?
  private var livePreviewSetupPlugin: LivePreviewSetupPlugin?
  private var accessorySetupPlugin: OmiAccessorySetupPlugin?
  private var livePreviewNotesPlugin: LivePreviewNotesPlugin?
  private let deviceToolsService = DeviceToolsService()
  private var notificationTitleOnKill: String?
  private var notificationBodyOnKill: String?

  var session: WCSession?
    var flutterWatchAPI: WatchRecorderFlutterAPI?
    private var watchRecoveryFlutterAPI: BleFlutterApi?
    var rayBanMetaHostApi: RayBanMetaHostApiImpl?
  private var isRecordingActive: Bool = false // Track recording state to handle app restarts

  private static let periodicSyncIdentifier = "com.omi.recording-sync.refresh"
  private var periodicSyncChannel: FlutterMethodChannel?
  private var periodicSyncReady = false

  private func schedulePeriodicSync() {
    let request = BGAppRefreshTaskRequest(identifier: Self.periodicSyncIdentifier)
    // Earliest eligibility only. iOS decides whether and when to grant a window.
    request.earliestBeginDate = Date(timeIntervalSinceNow: 60 * 60)
    do {
      try BGTaskScheduler.shared.submit(request)
    } catch {
      NSLog("[PeriodicSync] scheduling unavailable: %@", String(describing: error))
    }
  }

  private func runPeriodicSync(_ task: BGTask) {
    schedulePeriodicSync()
    guard periodicSyncReady, let channel = periodicSyncChannel else {
      // TODO(astra): WAL recovery is configured by the UI-isolate SyncProvider. (#5491)
      // There is no isolated headless WAL/account bootstrap. Do not boot the
      // ordinary app entrypoint here: it can start capture. Suspended-engine
      // refresh is supported; a cold-process grant safely waits for foreground.
      task.setTaskCompleted(success: false)
      return
    }
    var completed = false
    func finish(_ success: Bool) {
      guard !completed else { return }
      completed = true
      task.expirationHandler = nil
      task.setTaskCompleted(success: success)
    }
    task.expirationHandler = {
      DispatchQueue.main.async {
        guard !completed else { return }
        channel.invokeMethod("expire", arguments: nil)
        finish(false)
      }
    }
    channel.invokeMethod("wake", arguments: nil) { result in
      finish((result as? Bool) == true)
    }
  }

  override func application(
    _ application: UIApplication,
    didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?
  ) -> Bool {
    // iOS 18+: Apple's accessory session must be active before any CBCentralManager (OmiBleManager
    // creates its central through this session's gate). A no-op on iOS 17 and older.
    StartMeasure.start()
    OmiAccessorySession.shared.activate()
    OmiBluetoothLaunchDiagnostics.start()
    OmiLockedParkUploader.shared.tokenProvider = AppDelegate.lockedParkToken
    NotificationCenter.default.addObserver(
      self, selector: #selector(phoneBatteryStateChanged),
      name: UIDevice.batteryStateDidChangeNotification, object: nil
    )
    NotificationCenter.default.addObserver(
      self, selector: #selector(enableBackgroundBatteryMonitoring),
      name: UIApplication.didEnterBackgroundNotification, object: nil
    )
    NotificationCenter.default.addObserver(
      self, selector: #selector(disableBackgroundBatteryMonitoring),
      name: UIApplication.willEnterForegroundNotification, object: nil
    )
    NotificationCenter.default.addObserver(
      self, selector: #selector(recordMemoryWarning),
      name: UIApplication.didReceiveMemoryWarningNotification, object: nil
    )
    // A Bluetooth background launch can run without a Flutter scene.
    if OmiBluetoothLaunchDiagnostics.enabled {
      let restoreIDs = launchOptions?[.bluetoothCentrals] as? [String] ?? []
      if restoreIDs.contains(OmiBleManager.restoreIdentifier) ||
        !OmiSavedReconnectIntent().saved.isEmpty {
        _ = OmiBleManager.shared
      }
    }
    BGTaskScheduler.shared.register(forTaskWithIdentifier: Self.periodicSyncIdentifier, using: .main) { [weak self] task in
      guard let self = self else {
        task.setTaskCompleted(success: false)
        return
      }
      self.runPeriodicSync(task)
    }
    OnDeviceOverflowPlugin.registerBackgroundTask()
    // MetricKit summaries stay in a bounded in-memory queue until Dart drains
    // them behind consent, identity and the power-telemetry kill switch.
    if #available(iOS 13.0, *) { OmiMetricKitSubscriber.shared.register() }
    // The plugin registers in its own didFinishLaunching, which runs after launch under UIScene (iOS 18
    // raises). Register here first; its once-per-process guard makes the plugin's later calls no-ops.
    SwiftFlutterBackgroundServicePlugin.registerTaskIdentifier(
      taskIdentifier: SwiftFlutterBackgroundServicePlugin.taskIdentifier
    )
    // Same for flutter_foreground_task: its isBgTaskRegistered guard makes the plugin's own call a no-op.
    SwiftFlutterForegroundTaskPlugin.registerAppRefreshForBackgroundLaunch()
    QuickActionsIconPatcher.shared.startObserving()
    SwiftFlutterForegroundTaskPlugin.setPluginRegistrantCallback { registry in
      GeneratedPluginRegistrant.register(with: registry)
    }
    UNUserNotificationCenter.current().delegate = self as? UNUserNotificationCenterDelegate
    let launched = super.application(application, didFinishLaunchingWithOptions: launchOptions)
    SiriBridge.shared.installNativeAuthFence()
    SiriBridge.shared.retryPendingWipeOnLaunch()
    BGTaskScheduler.shared.cancel(
      taskRequestWithIdentifier: AppDelegate.unusedForegroundTaskRefreshIdentifier
    )
    if let url = AppLinks.shared.getLink(launchOptions: launchOptions) {
      AppLinks.shared.handleLink(url: url)
      return true
    }
    return launched
  }

  static func processStartMicros() -> Int64? {
    var mib = [CTL_KERN, KERN_PROC, KERN_PROC_PID, getpid()]
    var info = kinfo_proc()
    var size = MemoryLayout<kinfo_proc>.size
    guard sysctl(&mib, 4, &info, &size, nil, 0) == 0, size == MemoryLayout<kinfo_proc>.size else { return nil }
    let start = info.kp_proc.p_un.__p_starttime
    guard start.tv_sec > 0 else { return nil }
    return Int64(start.tv_sec) * 1_000_000 + Int64(start.tv_usec)
  }

  func didInitializeImplicitFlutterEngine(_ engineBridge: FlutterImplicitEngineBridge) {
    GeneratedPluginRegistrant.register(with: engineBridge.pluginRegistry)
    let messenger = engineBridge.applicationRegistrar.messenger()
    FlutterMethodChannel(name: "com.omi/launch", binaryMessenger: messenger).setMethodCallHandler { call, result in
      switch call.method {
      case "processStartMicros":
        result(AppDelegate.processStartMicros())
      case "clearLaunchBadge":
        // iOS 15 only has a synchronous setter. Leave the existing badge alone there.
        guard #available(iOS 16.0, *) else { return result(nil) }
        DispatchQueue.global(qos: .utility).async {
          UNUserNotificationCenter.current().setBadgeCount(0) { error in
            DispatchQueue.main.async {
              if error != nil {
                result(FlutterError(code: "badge_clear_failed", message: nil, details: nil))
              } else {
                result(nil)
              }
            }
          }
        }
      default:
        result(FlutterMethodNotImplemented)
      }
    }
    FlutterMethodChannel(name: "com.omi/bee_clipboard", binaryMessenger: messenger).setMethodCallHandler { call, result in
      guard call.method == "copy", let key = call.arguments as? String else { return result(FlutterMethodNotImplemented) }
      UIPasteboard.general.setItems([["public.utf8-plain-text": key]],
                                    options: [.localOnly: true, .expirationDate: Date().addingTimeInterval(60)])
      result(nil)
    }
    FlutterMethodChannel(name: "com.omi/disk_space", binaryMessenger: messenger).setMethodCallHandler { call, result in
      guard call.method == "getFreeDiskSpaceForPath" else { return result(FlutterMethodNotImplemented) }
      guard let args = call.arguments as? [String: Any], let path = args["path"] as? String else { return result(nil) }
      DispatchQueue.global(qos: .utility).async {
        let bytes = OmiFreeDiskSpace.bytes(at: URL(fileURLWithPath: path))
        DispatchQueue.main.async { result(bytes) }
      }
    }
    FlutterMethodChannel(name: "com.omi/pendant_journal", binaryMessenger: messenger).setMethodCallHandler { call, result in
      guard call.method == "directory" else { result(FlutterMethodNotImplemented); return }
      do {
        let files = FileManager.default
        var dir = try files.url(for: .applicationSupportDirectory, in: .userDomainMask,
                                appropriateFor: nil, create: true).appendingPathComponent("pendant-journal", isDirectory: true)
        try files.createDirectory(at: dir, withIntermediateDirectories: true,
                                  attributes: [.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication])
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try dir.setResourceValues(values)
        result(dir.path)
      } catch {
        result(FlutterError(code: "journal_directory", message: nil, details: nil))
      }
    }
    OmiPostHogSetup.register(messenger: messenger)
    FlutterMethodChannel(name: "com.omi/live_wal_receipt_durability", binaryMessenger: messenger)
      .setMethodCallHandler { call, result in
        guard call.method == "syncDirectory" else {
          result(FlutterMethodNotImplemented)
          return
        }
        guard let arguments = call.arguments as? [String: Any], let rawPath = arguments["path"] as? String else {
          result(FlutterError(code: "invalid_path", message: "directory path is required", details: nil))
          return
        }
        let documentsURL = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
        DispatchQueue.global(qos: .utility).async {
          do {
            try LiveWalReceiptDurability.syncDirectory(rawPath, documentsURL: documentsURL)
            DispatchQueue.main.async { result(nil) }
          } catch LiveWalReceiptDurabilityError.invalidPath {
            DispatchQueue.main.async {
              result(FlutterError(code: "invalid_path", message: "directory is outside app documents", details: nil))
            }
          } catch let LiveWalReceiptDurabilityError.syncFailed(message) {
            DispatchQueue.main.async {
              result(FlutterError(code: "directory_sync_failed", message: message, details: nil))
            }
          } catch {
            DispatchQueue.main.async {
              result(FlutterError(code: "directory_sync_failed", message: error.localizedDescription, details: nil))
            }
          }
        }
      }
    // Points of Interest in Power Profiler traces (SCA-9445): locked uplink park transitions and blocker
    // changes, which a Dart Timeline event never reaches. Rare events only; nothing per packet.
    let powerLog = OSLog(subsystem: "com.omi.power", category: .pointsOfInterest)
    FlutterMethodChannel(name: "com.omi/power_signpost", binaryMessenger: messenger).setMethodCallHandler { call, result in
      guard call.method == "event", let args = call.arguments as? [String: Any], let name = args["name"] as? String else {
        result(FlutterMethodNotImplemented); return
      }
      let detail = args["detail"] as? String ?? ""
      os_signpost(.event, log: powerLog, name: "omi", "%{public}@ %{public}@", name as NSString, detail as NSString)
      result(nil)
    }
    FlutterMethodChannel(name: "com.omi/device_health_policy", binaryMessenger: messenger).setMethodCallHandler { call, result in
      guard call.method == "setPolicy", let args = call.arguments as? [String: Any], let epoch = args["epoch"] as? NSNumber else {
        result(FlutterMethodNotImplemented); return
      }
      OmiBleManager.shared.setDeviceHealthPolicy(enabled: args["enabled"] as? Bool == true, epoch: epoch.int64Value, retire: args["retire"] as? Bool == true)
      result(nil)
    }
    let syncChannel = FlutterMethodChannel(name: "com.omi/periodic_recording_sync", binaryMessenger: messenger)
    periodicSyncChannel = syncChannel
    syncChannel.setMethodCallHandler { [weak self] call, result in
      guard call.method == "schedule", let self = self else {
        result(FlutterMethodNotImplemented)
        return
      }
      self.periodicSyncReady = true
      self.schedulePeriodicSync()
      result(nil)
    }
    SiriBridge.shared.attach(messenger: messenger)
    if #available(iOS 16.1, *) {
      liveActivityManager = LiveActivityManager(messenger: messenger)
    }
    #if compiler(>=6.4)
    if #available(iOS 16.0, *),
       let registrar = engineBridge.pluginRegistry.registrar(forPlugin: "OmiShortcutsButton") {
      registrar.register(OmiShortcutsButtonFactory(), withId: "omi/shortcuts_button")
    }
    #endif

    ttsMp3DecoderChannel = FlutterMethodChannel(
      name: "com.omi/tts_mp3_decoder",
      binaryMessenger: messenger
    )
    ttsMp3DecoderChannel?.setMethodCallHandler { call, result in
      guard call.method == "decode",
            let args = call.arguments as? [String: Any],
            let typedData = args["bytes"] as? FlutterStandardTypedData else {
        result(FlutterError(code: "invalid_mp3", message: "decode requires MP3 bytes", details: nil))
        return
      }
      DispatchQueue.global(qos: .userInitiated).async {
        var channels: Int32 = 0
        var sampleRate: Int32 = 0
        var samplesPerChannel: Int32 = 0
        var pcm: UnsafeMutablePointer<Int16>?
        let status = typedData.data.withUnsafeBytes { rawBuffer -> Int32 in
          guard let base = rawBuffer.bindMemory(to: UInt8.self).baseAddress else { return 1 }
          return omi_decode_mp3(
            base,
            Int32(typedData.data.count),
            &channels,
            &sampleRate,
            &samplesPerChannel,
            &pcm
          )
        }
        guard status == 0, let pcm else {
          DispatchQueue.main.async {
            result(FlutterError(
              code: "decode_failed",
              message: "MP3 prefix has no complete audio frame",
              details: nil
            ))
          }
          return
        }
        let byteCount = Int(samplesPerChannel * channels) * MemoryLayout<Int16>.size
        let output = Data(bytes: pcm, count: byteCount)
        omi_free_decoded_audio(pcm)
        DispatchQueue.main.async {
          result([
            "channels": channels,
            "sample_rate": sampleRate,
            "pcm": FlutterStandardTypedData(bytes: output)
          ])
        }
      }
    }
    ttsPcmPlayerChannel = FlutterMethodChannel(
      name: "com.omi/tts_pcm_player",
      binaryMessenger: messenger
    )
    ttsPcmPlayerChannel?.setMethodCallHandler { [weak self] call, result in
      self?.ttsPcmPlayer.handle(call, result: result)
    }

    // Read-only admission evidence for the separately signed capture lane.
    // Missing flags stay nil so Dart fails closed before app-owned networking.
    FlutterMethodChannel(name: "omi/physical_qualification", binaryMessenger: messenger)
      .setMethodCallHandler { call, result in
        guard call.method == "isolation" else {
          result(FlutterMethodNotImplemented)
          return
        }
        let info = Bundle.main.infoDictionary ?? [:]
        result([
          "bundle_id": Bundle.main.bundleIdentifier ?? "",
          "firebase_messaging_auto_init": info["FirebaseMessagingAutoInitEnabled"] ?? NSNull(),
          "firebase_crashlytics_collection": info["FirebaseCrashlyticsCollectionEnabled"] ?? NSNull(),
          "firebase_data_collection": info["FirebaseDataCollectionDefaultEnabled"] ?? NSNull()
        ])
      }

      
      
      if WCSession.isSupported() {
          let watchSession = WCSession.default
          session = watchSession
          watchSession.delegate = self
          watchSession.activate()

            flutterWatchAPI = WatchRecorderFlutterAPI(binaryMessenger: messenger)
            let api = RecorderHostApiImpl(session: watchSession, flutterWatchAPI: flutterWatchAPI)
            api.refreshWatchAccountContext()

            WatchRecorderHostAPISetup.setUp(binaryMessenger: messenger, api: api)
      }

      // Native BLE module — register Pigeon APIs
      NSLog("[OmiBle] Registering BLE Pigeon APIs")
      do {
          let messenger = messenger
          let bleFlutterApi = BleFlutterApi(binaryMessenger: messenger)
          watchRecoveryFlutterAPI = bleFlutterApi
          OmiBleManager.shared.setFlutterApi(bleFlutterApi)
          let bleHostApi = BleHostApiImpl(bleManager: OmiBleManager.shared)
          BleHostApiSetup.setUp(binaryMessenger: messenger, api: bleHostApi)
          NSLog("[OmiBle] BLE Pigeon APIs registered successfully")
      }

      // Apple's accessory picker, migration and removal (iOS 18+; reports unsupported elsewhere).
      accessorySetupPlugin = OmiAccessorySetupPlugin(messenger: messenger)

      // Ray-Ban Meta (Meta Wearables DAT camera + Bluetooth HFP mic) — Pigeon APIs.
      // Registered unconditionally; the impl reports availability mode based on
      // whether the DAT SDK is linked into this build.
      do {
          let messenger = messenger
          let rayBanFlutterApi = RayBanMetaFlutterAPI(binaryMessenger: messenger)
          let rayBanApi = RayBanMetaHostApiImpl(flutterAPI: rayBanFlutterApi)
          rayBanMetaHostApi = rayBanApi
          RayBanMetaHostAPISetup.setUp(binaryMessenger: messenger, api: rayBanApi)
      }

      // Native capture admission latch. Mute is applied before Dart persists
      // its preference; unmute is released only after the durable canonical
      // preference matches the requested revision.
      capturePolicyChannel = FlutterMethodChannel(
          name: "com.omi/capture_policy",
          binaryMessenger: messenger
      )
      capturePolicyChannel?.setMethodCallHandler { [weak self] call, result in
          if call.method == "enterLockedPark" {
              let parked = OmiBleManager.shared.enterLockedPark(call.arguments as? [String: Any] ?? [:])
              // Hear the charger while Dart sleeps: a charging phone may drain its backlog.
              if parked {
                  UIDevice.current.isBatteryMonitoringEnabled = true
                  self?.phoneBatteryState = UIDevice.current.batteryState
              }
              result(parked)
              return
          }
          if call.method == "exitLockedPark" {
              let files = OmiBleManager.shared.exitLockedPark()
              if UIApplication.shared.applicationState != .background {
                  UIDevice.current.isBatteryMonitoringEnabled = false
                  self?.phoneBatteryState = .unknown
              }
              result(files.map { file in
                  let receipt = file.appendingPathExtension("uploaded.json")
                  return ["path": file.path, "receipt": (try? String(contentsOf: receipt, encoding: .utf8)) ?? ""]
              })
              return
          }
          if call.method == "claimLockedPark", let names = call.arguments as? [String] {
              guard !OmiBatchAudioWriter.shared.lockedParkActive else { result(false); return }
              OmiLockedParkUploader.shared.release(Set(names)) { result(true) }
              return
          }
          if call.method == "getRevision" {
              result(CaptureAdmissionPolicy.currentProcessRevision())
              return
          }
          guard call.method == "setMuted" else {
              result(FlutterMethodNotImplemented)
              return
          }
          guard let args = call.arguments as? [String: Any],
                let muted = args["muted"] as? Bool,
                let revision = CaptureAdmissionPolicy.channelRevision(args["revision"]),
                revision >= 0 else {
              result(FlutterError(
                  code: "INVALID_CAPTURE_POLICY",
                  message: "setMuted requires {muted: bool, revision: nonnegative int}",
                  details: nil
              ))
              return
          }

          switch CaptureAdmissionPolicy.applyProcessUpdate(
              muted: muted,
              revision: revision,
              defaults: .standard
          ) {
          case .applied:
              // This acknowledges the process latch only. It deliberately
              // does not wait for BLE/audio queue drains.
              result(nil)
          case let .stale(currentRevision):
              result(FlutterError(
                  code: "STALE_CAPTURE_POLICY",
                  message: "capture policy revision is older than native state",
                  details: ["currentRevision": currentRevision]
              ))
          case .persistenceNotReady:
              result(FlutterError(
                  code: "CAPTURE_POLICY_NOT_PERSISTED",
                  message: "unmute requires the matching durable capture policy",
                  details: nil
              ))
          }
      }

      // A live-capture WAL drain gets only iOS's bounded background execution
      // window. Dart limits background work to bounded phone-local drain passes
      // and releases this lease when the pass finishes.
      syncTransferChannel = FlutterMethodChannel(
          name: "com.friend.ios/sync_transfer",
          binaryMessenger: messenger
      )
      syncTransferChannel?.setMethodCallHandler { [weak self] call, result in
          guard let self else {
              result(nil)
              return
          }
          switch call.method {
          case "start":
              self.syncTransferLease.start()
              result(nil)
          case "stop":
              self.syncTransferLease.stop()
              result(nil)
          default:
              result(FlutterMethodNotImplemented)
          }
      }

    //Creates a method channel to handle notifications on kill
    methodChannel = FlutterMethodChannel(name: "com.friend.ios/notifyOnKill", binaryMessenger: messenger)
    methodChannel?.setMethodCallHandler { [weak self] (call, result) in
      self?.handleMethodCall(call, result: result)
    }
    
    // Create Apple Reminders method channel
    appleRemindersChannel = FlutterMethodChannel(name: "com.omi.apple_reminders", binaryMessenger: messenger)
    appleRemindersChannel?.setMethodCallHandler { [weak self] (call, result) in
      self?.handleAppleRemindersCall(call, result: result)
    }

    // Create Apple Health method channel
    appleHealthChannel = FlutterMethodChannel(name: "com.omi.apple_health", binaryMessenger: messenger)
    appleHealthChannel?.setMethodCallHandler { [weak self] (call, result) in
      self?.handleAppleHealthCall(call, result: result)
    }

    // Read-only device calendars (EventKit) for meeting context
    deviceCalendarChannel = FlutterMethodChannel(name: "com.omi/device_calendar", binaryMessenger: messenger)
    deviceCalendarChannel?.setMethodCallHandler { [weak self] (call, result) in
      self?.deviceCalendarService.handleMethodCall(call, result: result)
    }

    // Create the on-device tool surface method channel
    deviceToolsChannel = FlutterMethodChannel(name: "com.omi.device_tools", binaryMessenger: messenger)
    deviceToolsChannel?.setMethodCallHandler { [weak self] (call, result) in
      self?.deviceToolsService.handleMethodCall(call, result: result)
    }

    // Chat video attachments: sample frames + audio on device instead of uploading the clip
    chatVideoSampler = ChatVideoSampler(messenger: messenger)

    // Create Speech Recognition method channel
    _ = OnDeviceOverflowPlugin(messenger: messenger)
    // On-device live preview for local-preview listen sessions (display only).
    livePreviewPlugin = LivePreviewPlugin(messenger: messenger)
    livePreviewSetupPlugin = LivePreviewSetupPlugin(messenger: messenger)
    // On-device live notes for those sessions (Apple Foundation Models, display only).
    livePreviewNotesPlugin = LivePreviewNotesPlugin(messenger: messenger)
    let speechChannel = FlutterMethodChannel(name: "com.omi.ios/speech", binaryMessenger: messenger)
    let speechHandler = SpeechRecognitionHandler()
    speechChannel.setMethodCallHandler { (call, result) in
        speechHandler.handle(call, result: result)
    }

    // `read` is a snapshot and restores monitoring, so foreground telemetry cannot leave it enabled.
    // While backgrounded (or in native park), monitoring stays on so `onBatteryStateChanged` delivers
    // both plug-in and unplug edges to BacklogPacing even if native park is disabled or refused.
    phoneBatteryChannel = FlutterMethodChannel(name: "com.omi/phone_battery", binaryMessenger: messenger)
    phoneBatteryChannel?.setMethodCallHandler { [weak self] call, result in
        if call.method == "cpuMillis" {
            var usage = rusage()
            guard getrusage(RUSAGE_SELF, &usage) == 0 else { result(nil); return }
            let seconds = Int64(usage.ru_utime.tv_sec) + Int64(usage.ru_stime.tv_sec)
            let micros = Int64(usage.ru_utime.tv_usec) + Int64(usage.ru_stime.tv_usec)
            result(seconds * 1000 + micros / 1000)
            return
        }
        if call.method == "takeMetricKitPayloads" {
            if #available(iOS 13.0, *) {
                result(OmiMetricKitSubscriber.shared.take())
            } else {
                result([[String: Any]]())
            }
            return
        }
        if call.method == "clearMetricKitPayloads" {
            if #available(iOS 13.0, *) { OmiMetricKitSubscriber.shared.clear() }
            result(nil)
            return
        }
        if call.method == "setMetricKitCollection" {
            if #available(iOS 13.0, *) {
                OmiMetricKitSubscriber.shared.setCollection((call.arguments as? Bool) == true)
            }
            result(nil)
            return
        }
        guard call.method == "read" else {
            result(FlutterMethodNotImplemented)
            return
        }
        let device = UIDevice.current
        let wasMonitoring = device.isBatteryMonitoringEnabled
        device.isBatteryMonitoringEnabled = true
        defer { device.isBatteryMonitoringEnabled = wasMonitoring }
        let level = device.batteryLevel
        let state = device.batteryState
        if !wasMonitoring { self?.phoneBatteryState = state }
        guard level >= 0, level <= 1, state != .unknown else {
            result(FlutterError(code: "battery_unavailable", message: "Phone battery unavailable", details: nil))
            return
        }
        let thermal: String?
        switch ProcessInfo.processInfo.thermalState {
        case .nominal: thermal = "nominal"
        case .fair: thermal = "fair"
        case .serious: thermal = "serious"
        case .critical: thermal = "critical"
        @unknown default: thermal = nil
        }
        var snapshot: [String: Any] = [
            "battery_level": Int((level * 100).rounded()),
            "battery_charging": state == .charging || state == .full,
            "os_battery_saver": ProcessInfo.processInfo.isLowPowerModeEnabled
        ]
        if let thermal { snapshot["thermal_state"] = thermal }
        result(snapshot)
    }

    // Dart asks again when Firebase has no APNs token: under UIScene the launch-time
    // delivery can precede Firebase setup or this engine's plugin, and is not repeated.
    FlutterMethodChannel(name: "com.omi/push_registration", binaryMessenger: messenger)
      .setMethodCallHandler { call, result in
        guard call.method == "registerForRemoteNotifications" else {
          result(FlutterMethodNotImplemented)
          return
        }
        DispatchQueue.main.async { UIApplication.shared.registerForRemoteNotifications() }
        result(nil)
      }

    // TestFlight environment detection
    let envChannel = FlutterMethodChannel(name: "com.omi/environment", binaryMessenger: messenger)
    envChannel.setMethodCallHandler { (call, result) in
        if call.method == "isTestFlight" {
            let isTestFlight = Bundle.main.appStoreReceiptURL?.lastPathComponent == "sandboxReceipt"
            result(isTestFlight)
        } else {
            result(FlutterMethodNotImplemented)
        }
    }

    // Audio session configuration for Bluetooth microphone support
    let audioSessionChannel = FlutterMethodChannel(name: "com.omi.ios/audioSession", binaryMessenger: messenger)
    // Voice notes switch the shared session to .playAndRecord + Bluetooth and put it
    // back on release (left active, HFP keeps the app unsuspended). Calls and Ray-Ban
    // capture share the session; OmiVoiceNoteAudioSession keeps a release off theirs.
    let voiceNoteSession = OmiVoiceNoteAudioSession(
        backend: OmiSharedAudioSessionBackend(),
        isCallActive: { OmiCallAudioOwnership.isCallActive },
        isGlassesCaptureRunning: { [weak self] in self?.rayBanMetaHostApi?.isAudioCaptureRunning == true }
    )
    OmiCallAudioOwnership.onCallEnded = {
        let outcome = voiceNoteSession.callEnded()
        if outcome == .released { NSLog("[AudioSession] released voice-note session deferred by a call") }
    }
    audioSessionChannel.setMethodCallHandler { (call, result) in
        do {
            switch call.method {
            case "configureForBluetooth":
                try voiceNoteSession.configure()
                result(true)
            case "deactivate":
                // A deferred release is done as far as Dart is concerned: it runs when the call ends.
                _ = try voiceNoteSession.release()
                result(true)
            default:
                result(FlutterMethodNotImplemented)
            }
        } catch {
            result(FlutterError(code: "AUDIO_SESSION_ERROR", message: error.localizedDescription, details: nil))
        }
    }

    // Battery widget channel — writes Omi device battery to the shared App Group
    // so the WidgetKit extension can read it.
    let batteryWidgetChannel = FlutterMethodChannel(name: "com.omi.battery_widget", binaryMessenger: messenger)
    batteryWidgetChannel.setMethodCallHandler { (call, result) in
      let defaults = UserDefaults(suiteName: "group.com.friend-app-with-wearable.ios12")
      guard let args = call.arguments as? [String: Any] else {
        result(FlutterMethodNotImplemented)
        return
      }
      // Unchanged values must not launch a widget extension. Mute is painted
      // only by the battery widget, so it reloads that kind alone.
      switch call.method {
      case "updateBatteryInfo":
        let next = OmiWidgetReloadPolicy.batteryInfo(
          deviceName: args["deviceName"] as? String,
          batteryLevel: args["batteryLevel"] as? Int,
          deviceType: args["deviceType"] as? String,
          isConnected: args["isConnected"] as? Bool
        )
        if let defaults, !OmiWidgetReloadPolicy.shouldWrite(OmiWidgetReloadPolicy.storedBatteryInfo(defaults), next) {
          result(nil)
          return
        }
        defaults.map { try? SafeDefaults.store(.string(next.deviceName), forKey: "widget_device_name", in: $0) }
        defaults.map { try? SafeDefaults.store(.int(next.batteryLevel), forKey: "widget_battery_level", in: $0) }
        defaults.map { try? SafeDefaults.store(.string(next.deviceType), forKey: "widget_device_type", in: $0) }
        defaults.map { try? SafeDefaults.store(.bool(next.isConnected), forKey: "widget_is_connected", in: $0) }
        defaults.map { try? SafeDefaults.store(.date(Date()), forKey: "widget_last_updated", in: $0) }
        // NOTE: isMuted is intentionally NOT written here — only updateMuteState controls it
        if #available(iOS 14.0, *) {
          WidgetCenter.shared.reloadTimelines(ofKind: OmiWidgetReloadPolicy.batteryWidgetKind)
        }
      case "updateChargingState":
        let isCharging = (args["isCharging"] as? Bool) ?? (args["isCharging"] as? NSNumber)?.boolValue ?? false
        if let defaults, !OmiWidgetReloadPolicy.shouldWriteFlag(
          stored: OmiWidgetReloadPolicy.storedFlag(defaults, key: "widget_is_charging"), next: isCharging
        ) {
          result(nil)
          return
        }
        defaults.map { try? SafeDefaults.store(.bool(isCharging), forKey: "widget_is_charging", in: $0) }
        if #available(iOS 14.0, *) {
          WidgetCenter.shared.reloadTimelines(ofKind: OmiWidgetReloadPolicy.batteryWidgetKind)
        }
      case "updateMuteState":
        let isMuted = (args["isMuted"] as? Bool) ?? (args["isMuted"] as? NSNumber)?.boolValue ?? false
        if let defaults, !OmiWidgetReloadPolicy.shouldWriteFlag(
          stored: OmiWidgetReloadPolicy.storedFlag(defaults, key: "widget_is_muted"), next: isMuted
        ) {
          result(nil)
          return
        }
        defaults.map { try? SafeDefaults.store(.bool(isMuted), forKey: "widget_is_muted", in: $0) }
        if #available(iOS 14.0, *) {
          WidgetCenter.shared.reloadTimelines(ofKind: OmiWidgetReloadPolicy.batteryWidgetKind)
        }
      case "updateWidgetData":
        // A JSON document for a Home Screen widget (Devices, Up next, Latest); a missing one clears it.
        let kinds = [
          "widget_devices": "OmiBatteryWidget",
          "widget_up_next": "OmiUpNextWidget",
          "widget_latest": "OmiLatestWidget",
        ]
        guard let key = args["key"] as? String, let kind = kinds[key] else {
          result(FlutterError(code: "UNKNOWN_WIDGET_KEY", message: "No widget reads this key", details: args["key"]))
          return
        }
        let json = args["json"] as? String
        if let defaults, !OmiWidgetReloadPolicy.shouldWriteDocument(stored: defaults.string(forKey: key), next: json) {
          result(nil)
          return
        }
        if let json {
          defaults.map { try? SafeDefaults.store(.string(json), forKey: key, in: $0) }
        } else {
          defaults?.removeObject(forKey: key)
        }
        if #available(iOS 14.0, *) {
          WidgetCenter.shared.reloadTimelines(ofKind: kind)
        }
      default:
        result(FlutterMethodNotImplemented)
        return
      }
      result(nil)
    }

    // Register Phone Calls plugin
    if let registrar = engineBridge.pluginRegistry.registrar(forPlugin: "OmiPhoneCallsPlugin") {
      OmiPhoneCallsPlugin.register(with: registrar)
    } else {
      NSLog("[AppDelegate] Phone calls plugin registrar unavailable")
    }
  }

  private func endNativeSyncTransferBackgroundTask() {
    guard syncTransferBackgroundTask != .invalid else { return }
    let task = syncTransferBackgroundTask
    syncTransferBackgroundTask = .invalid
    UIApplication.shared.endBackgroundTask(task)
  }

  /// Swaps the engine-less storyboard controller for a plain notice before the
  /// window is shown, so nothing in this launch touches the missing engine.
  /// See FlutterLaunchEngineGuard for why the engine can be absent.
  func showFlutterEngineUnavailableNotice(in sceneWindow: UIWindow?) {
    #if DEBUG
    let debugBuild = true
    #else
    let debugBuild = false
    #endif
    let displayName =
      (Bundle.main.object(forInfoDictionaryKey: "CFBundleDisplayName") as? String) ?? "Omi"
    let message = FlutterLaunchEngineGuard.unavailableNotice(
      debugBuild: debugBuild,
      bundleDisplayName: displayName
    )
    NSLog("[OmiLaunch] Flutter engine unavailable at launch; skipping plugin registration.\n%@", message)

    let notice = UIViewController()
    notice.view.backgroundColor = .systemBackground
    let label = UILabel()
    label.numberOfLines = 0
    label.textAlignment = .center
    label.font = .preferredFont(forTextStyle: .body)
    label.textColor = .label
    label.text = message
    label.translatesAutoresizingMaskIntoConstraints = false
    notice.view.addSubview(label)
    NSLayoutConstraint.activate([
      label.leadingAnchor.constraint(equalTo: notice.view.layoutMarginsGuide.leadingAnchor, constant: 16),
      label.trailingAnchor.constraint(equalTo: notice.view.layoutMarginsGuide.trailingAnchor, constant: -16),
      label.centerYAnchor.constraint(equalTo: notice.view.centerYAnchor),
    ])
    // Also covers an iOS background relaunch (BLE/VoIP): nothing is drawn
    // until the user foregrounds the app, and this is what they see then.
    sceneWindow?.rootViewController = notice
    sceneWindow?.makeKeyAndVisible()
  }

  override func application(_ application: UIApplication, handleEventsForBackgroundURLSession identifier: String,
                            completionHandler: @escaping () -> Void) {
    guard identifier == OmiLockedParkUploader.identifier else {
      super.application(application, handleEventsForBackgroundURLSession: identifier, completionHandler: completionHandler)
      return
    }
    OmiLockedParkUploader.shared.reconnect(completionHandler)
  }

  override func application(_ application: UIApplication,
                            supportedInterfaceOrientationsFor window: UIWindow?) -> UIInterfaceOrientationMask {
    OmiOrientationRule.mask(for: window?.windowScene)
  }

  override func applicationDidEnterBackground(_ application: UIApplication) {
    OmiBluetoothLaunchDiagnostics.record("background")
    super.applicationDidEnterBackground(application)
    OmiBleManager.shared.markBackgroundTelemetryStart()
    if #available(iOS 13.0, *) {
      // The plugin delegate schedules this request from the super call above;
      // cancel it after delegate dispatch so an idle app is not woken for an
      // empty 25-second operation.
      BGTaskScheduler.shared.cancel(
        taskRequestWithIdentifier: AppDelegate.unusedForegroundTaskRefreshIdentifier
      )
    }
  }

  override func applicationDidBecomeActive(_ application: UIApplication) {
    OmiBleManager.shared.markBackgroundTelemetryEnd()
    super.applicationDidBecomeActive(application)
  }

  // Meta AI app calls back into this app to finish Ray-Ban Meta registration
  // (AppLinkURLScheme in the MWDAT Info.plist dictionary).
  override func application(
    _ app: UIApplication,
    open url: URL,
    options: [UIApplication.OpenURLOptionsKey: Any] = [:]
  ) -> Bool {
    if rayBanMetaHostApi?.handleUrl(url) == true {
      return true
    }
    return super.application(app, open: url, options: options)
  }

  private func handleMethodCall(_ call: FlutterMethodCall, result: @escaping FlutterResult) {
    switch call.method {
      case "setNotificationOnKillService":
        handleSetNotificationOnKillService(call: call)
      default:
        result(FlutterMethodNotImplemented)
    }
  }

  private func handleSetNotificationOnKillService(call: FlutterMethodCall) {
    NSLog("handleMethodCall: setNotificationOnKillService")
    
    if let args = call.arguments as? Dictionary<String, Any> {
      notificationTitleOnKill = args["title"] as? String
      notificationBodyOnKill = args["description"] as? String
    }
    
  }
  
  private func handleAppleRemindersCall(_ call: FlutterMethodCall, result: @escaping FlutterResult) {
    appleRemindersService.handleMethodCall(call, result: result)
  }

  private func handleAppleHealthCall(_ call: FlutterMethodCall, result: @escaping FlutterResult) {
    appleHealthService.handleMethodCall(call, result: result)
  }

  // MARK: - Silent Push for Apple Reminders Auto-Sync

  override func application(
      _ application: UIApplication,
      didReceiveRemoteNotification userInfo: [AnyHashable: Any],
      fetchCompletionHandler completionHandler: @escaping (UIBackgroundFetchResult) -> Void
  ) {
      // Check if it's Apple Reminders sync
      if let type = userInfo["type"] as? String, type == "apple_reminders_sync" {
          handleAppleRemindersSync(userInfo: userInfo, completionHandler: completionHandler)
          return
      }

      // Also check nested under "data" key (some FCM configurations)
      if let data = userInfo["data"] as? [String: Any],
         let type = data["type"] as? String,
         type == "apple_reminders_sync" {
          handleAppleRemindersSync(userInfo: data, completionHandler: completionHandler)
          return
      }

      #if canImport(klaviyo_flutter_sdk)
      let apsPayload = userInfo["aps"] as? [String: Any]
      if userInfo["_k"] != nil, apsPayload?["alert"] == nil {
          KlaviyoFlutterSdkPlugin.shared.handleSilentPush(userInfo: userInfo)
      }
      #endif

      super.application(application, didReceiveRemoteNotification: userInfo, fetchCompletionHandler: completionHandler)
  }

  override func userNotificationCenter(
      _ center: UNUserNotificationCenter,
      didReceive response: UNNotificationResponse,
      withCompletionHandler completionHandler: @escaping () -> Void
  ) {
      #if canImport(klaviyo_flutter_sdk)
      if response.notification.request.content.userInfo["_k"] != nil {
          KlaviyoFlutterSdkPlugin.shared.handleNotificationResponse(response)
          completionHandler()
          return
      }
      #endif
      super.userNotificationCenter(center, didReceive: response, withCompletionHandler: completionHandler)
  }

  private func handleAppleRemindersSync(
      userInfo: [AnyHashable: Any],
      completionHandler: @escaping (UIBackgroundFetchResult) -> Void
  ) {
      guard let itemsJson = userInfo["items"] as? String else {
          completionHandler(.failed)
          return
      }

      let exportedMappings = appleRemindersService.syncBatchFromJSON(itemsJson)

      if !exportedMappings.isEmpty {
          DispatchQueue.main.async {
              self.appleRemindersChannel?.invokeMethod("markExportedBatch", arguments: ["mappings": exportedMappings])
          }
      }

      completionHandler(exportedMappings.isEmpty ? .noData : .newData)
  }

  override func applicationWillEnterForeground(_ application: UIApplication) {
    OmiBluetoothLaunchDiagnostics.record("foreground")
    super.applicationWillEnterForeground(application)
    OmiBleManager.shared.reconnectStalePeripherals()
  }

  @objc private func enableBackgroundBatteryMonitoring() {
    let device = UIDevice.current
    if !device.isBatteryMonitoringEnabled {
      device.isBatteryMonitoringEnabled = true
      phoneBatteryState = device.batteryState
    }
  }

  @objc private func disableBackgroundBatteryMonitoring() {
    UIDevice.current.isBatteryMonitoringEnabled = false
    phoneBatteryState = .unknown
  }

  @objc private func phoneBatteryStateChanged() {
    let device = UIDevice.current
    let state = device.batteryState
    // Turning monitoring on for a `read` also posts this; only a real change is news.
    guard device.isBatteryMonitoringEnabled, state != .unknown, state != phoneBatteryState,
          device.batteryLevel >= 0 else { return }
    phoneBatteryState = state
    phoneBatteryChannel?.invokeMethod("onBatteryStateChanged", arguments: [
      "battery_charging": state == .charging || state == .full,
      "battery_level": Int((device.batteryLevel * 100).rounded()),
    ])
  }

  /// A Firebase ID token for a parked upload, refreshed by Firebase when it is about to expire.
  /// Only reads the signed-in user: unlike `SiriSession.requireFirebaseOwner`, a mismatch signs
  /// nobody out.
  private static func lockedParkToken(uid: String, forceRefresh: Bool, completion: @escaping (String?) -> Void) {
    DispatchQueue.main.async {
      guard FirebaseApp.app() != nil, let user = Auth.auth().currentUser, user.uid == uid else {
        completion(nil)
        return
      }
      var task = UIBackgroundTaskIdentifier.invalid
      var finished = false
      func finish(_ token: String?) {
        guard !finished else { return }
        finished = true
        completion(token)
        if task != .invalid { UIApplication.shared.endBackgroundTask(task) }
      }
      task = UIApplication.shared.beginBackgroundTask(withName: "omi-locked-park-token") { finish(nil) }
      user.getIDTokenForcingRefresh(forceRefresh) { token, _ in
        // The account may have changed while Firebase refreshed.
        finish(Auth.auth().currentUser?.uid == uid ? token : nil)
      }
    }
  }

  @objc private func recordMemoryWarning() {
    OmiBluetoothLaunchDiagnostics.record("memory_warning")
  }

  func detachBleFromFlutter() {
    guard watchRecoveryFlutterAPI != nil else { return }
    OmiBleManager.shared.detachFlutterApi()
    watchRecoveryFlutterAPI = nil
  }

  override func applicationWillTerminate(_ application: UIApplication) {
    detachBleFromFlutter()
    OmiBluetoothLaunchDiagnostics.record("terminate")
    QuickActionsIconPatcher.shared.stopObserving()
    OmiBleManager.shared.disconnectAllPeripherals()
    OmiBatchAudioWriter.shared.finishForTermination()
    if #available(iOS 16.1, *) {
      LiveActivityManager.endAllBeforeTermination()
    }

    // If title and body are nil, then we don't need to show notification.
    guard let title = notificationTitleOnKill, let body = notificationBodyOnKill else { return }

    let content = UNMutableNotificationContent()
    content.title = title
    content.body = body
    let trigger = UNTimeIntervalNotificationTrigger(timeInterval: 1, repeats: false)
    let request = UNNotificationRequest(identifier: "notification on app kill", content: content, trigger: trigger)

    NSLog("Running applicationWillTerminate")

    UNUserNotificationCenter.current().add(request) { (error) in
      if let error = error {
        NSLog("Failed to show notification on kill service => error: \(error.localizedDescription)")
      } else {
        NSLog("Show notification on kill now")
      }
    }
    }

    private func handleAudioChunk(_ message: [String: Any]) {
        guard isRecordingActive else {
            print("Ignoring audio chunk - recording not active") // probably started recording with main omi app closed
            return
        }

        guard let audioChunk = message["audioChunk"] as? Data,
              let chunkIndex = message["chunkIndex"] as? Int,
              let isLast = message["isLast"] as? Bool,
              let sampleRate = message["sampleRate"] as? Double else {
            return
        }

        // Each chunk goes straight to Flutter's capture path, the only consumer of Watch audio.
        guard let payload = WatchAudioChunkRelay.flutterPayload(for: audioChunk) else { return }
        let flutterData = FlutterStandardTypedData(bytes: payload)
        self.flutterWatchAPI?.onAudioChunk(audioChunk: flutterData, chunkIndex: Int64(chunkIndex), isLast: isLast, sampleRate: sampleRate) { result in
            switch result {
            case .success:
                break
            case .failure(let error):
                print("Audio chunk \(chunkIndex) sent to Flutter - Error: \(error.message)")
            }
        }
    }
}

func registerPlugins(registry: FlutterPluginRegistry) {
  GeneratedPluginRegistrant.register(with: registry)
}

extension AppDelegate: WCSessionDelegate {
    
    func session(_ session: WCSession, activationDidCompleteWith activationState: WCSessionActivationState, error: Error?) {
        if activationState == .activated { RecorderHostApiImpl(session: session).refreshWatchAccountContext() }
    }
    
    func sessionDidBecomeInactive(_ session: WCSession) {
        print("Session Watch Become Inactive")
    }
    
    func sessionDidDeactivate(_ session: WCSession) {
        print("Session Watch Deactivate")
    }
    
    func session(_ session: WCSession, didReceive file: WCSessionFile) {
        guard file.metadata?["method"] as? String == "watchRecordingFile",
              let encoded = file.metadata?["recording"] as? Data,
              let metadata = try? JSONDecoder().decode(WatchRecordingMetadata.self, from: encoded),
              let owner = UserDefaults.standard.string(forKey: "flutter.uid"), !owner.isEmpty else { return }
        let configuredDirectory = UserDefaults.standard.string(forKey: "flutter.batchAudioDir") ?? ""
        let directory = configuredDirectory.isEmpty
            ? FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0].path : configuredDirectory
        do {
            // Must finish synchronously: WCSession removes file.fileURL on return.
            let digest = try WatchRecordingInbox.receive(file.fileURL, metadata: metadata,
                directory: URL(fileURLWithPath: directory, isDirectory: true), ownerUID: owner)
            session.transferUserInfo(["method": "watchRecordingReceipt", "fileName": metadata.fileName, "digest": digest])
            DispatchQueue.main.async {
                self.watchRecoveryFlutterAPI?.onBatchRecordingFinalized(fileName: metadata.fileName) { _ in }
            }
        } catch {
            // No receipt: the Watch retains its source and retries. Never log audio or account IDs.
            NSLog("[WatchRecovery] File not accepted; retained on Watch")
        }
    }

    // Receive a message from watch (foreground/active)
    func session(_ session: WCSession, didReceiveMessage message: [String : Any]) {
        Task {
            guard let method = message["method"] as? String else {
                return
            }

            switch method {
            case "startRecording":
                self.isRecordingActive = true
                
                DispatchQueue.main.async {
                    self.flutterWatchAPI?.onRecordingStarted() { result in
                        switch result {
                        case .success:
                            break
                        case .failure(let error):
                            print("iOS: Recording started notification sent to Flutter - Error: \(error.message)")
                        }
                    }
                }
            case "stopRecording":
                self.isRecordingActive = false
                self.flutterWatchAPI?.onRecordingStopped() { result in
                    switch result {
                    case .success:
                        break
                    case .failure(let error):
                        print("Recording stopped on Flutter - Error: \(error.message)")
                    }
                }
            case "sendAudioData":
                if let audioData = message["audioData"] as? Data {
                    // Prepend 3 dummy bytes for single-shot audio data
                    var prefixed = Data([0x00, 0x00, 0x00])
                    prefixed.append(audioData)
                    let flutterData = FlutterStandardTypedData(bytes: prefixed)
                    self.flutterWatchAPI?.onAudioData(audioData: flutterData) { result in
                        switch result {
                        case .success:
                            break
                        case .failure(let error):
                            print("Audio data sent to Flutter - Error: \(error.message)")
                        }
                    }
                } else {
                    print("Failed to cast audioData as Data - received type: \(type(of: message["audioData"]))")
                }
            case "sendAudioChunk":
                self.handleAudioChunk(message)
            case "recordingError":
                if let error = message["error"] as? String {
                    self.flutterWatchAPI?.onRecordingError(error: error) { result in
                        switch result {
                        case .success:
                            break
                        case .failure(let error):
                            print("Recording error sent to Flutter - Error: \(error.message)")
                        }
                    }
                }
            case "microphonePermissionResult":
                if let granted = message["granted"] as? Bool {
                    self.flutterWatchAPI?.onMicrophonePermissionResult(granted: granted) { result in
                        switch result {
                        case .success:
                            break
                        case .failure(let error):
                            print("Microphone permission result sent to Flutter - Error: \(error.message)")
                        }
                    }
                }
            case "batteryUpdate":
                if let batteryLevel = message["batteryLevel"] as? Double,
                   let batteryState = message["batteryState"] as? Int {
                    try? SafeDefaults.store(.double(batteryLevel), forKey: "watch_battery_level")
                    try? SafeDefaults.store(.int(batteryState), forKey: "watch_battery_state")
                    try? SafeDefaults.store(.date(Date()), forKey: "watch_battery_last_updated")
                    
                    DispatchQueue.main.async {
                        self.flutterWatchAPI?.onWatchBatteryUpdate(batteryLevel: batteryLevel, batteryState: Int64(batteryState)) { result in
                            switch result {
                            case .success:
                                break
                            case .failure(let error):
                                print("iOS: Battery update sent to Flutter - Error: \(error.message)")
                            }
                        }
                    }
                }
            case "watchInfoUpdate":
                if let name = message["name"] as? String,
                   let model = message["model"] as? String,
                   let systemVersion = message["systemVersion"] as? String,
                   let localizedModel = message["localizedModel"] as? String {

                    try? SafeDefaults.store(.string(name), forKey: "watch_device_name")
                    try? SafeDefaults.store(.string(model), forKey: "watch_device_model")
                    try? SafeDefaults.store(.string(systemVersion), forKey: "watch_system_version")
                    try? SafeDefaults.store(.string(localizedModel), forKey: "watch_localized_model")
                    try? SafeDefaults.store(.date(Date()), forKey: "watch_info_last_updated")
                }
            default:
                print("Unknown method: \(method)")
            }
        }
    }
    
    // Receive user info from watch (background/offline)
    // Used for 1.5 second audio chunks when screen is off or app is backgrounded
    func session(_ session: WCSession, didReceiveUserInfo userInfo: [String : Any]) {
        
        Task {
            guard let method = userInfo["method"] as? String else {
                return
            }
            
            switch method {
            case "sendAudioChunk":
                self.handleAudioChunk(userInfo)
            case "stopRecording":
                self.isRecordingActive = false
                    self.flutterWatchAPI?.onRecordingStopped() { result in
                    switch result {
                    case .success:
                        break
                    case .failure(let error):
                        print("Stop recording (background) sent to Flutter - Error: \(error.message)")
                    }
                }
            case "recordingError":
                if let error = userInfo["error"] as? String {
                    self.flutterWatchAPI?.onRecordingError(error: error) { result in
                        switch result {
                        case .success:
                            break
                        case .failure(let error):
                            print("Recording error (background) sent to Flutter - Error: \(error.message)")
                        }
                    }
                }
            case "batteryUpdate":
                if let batteryLevel = userInfo["batteryLevel"] as? Double,
                   let batteryState = userInfo["batteryState"] as? Int {
                    try? SafeDefaults.store(.double(batteryLevel), forKey: "watch_battery_level")
                    try? SafeDefaults.store(.int(batteryState), forKey: "watch_battery_state")
                    try? SafeDefaults.store(.date(Date()), forKey: "watch_battery_last_updated")
                    
                    DispatchQueue.main.async {
                        self.flutterWatchAPI?.onWatchBatteryUpdate(batteryLevel: batteryLevel, batteryState: Int64(batteryState)) { result in
                            switch result {
                            case .success:
                                break
                            case .failure(let error):
                                print("iOS: Background battery update sent to Flutter - Error: \(error.message)")
                            }
                        }
                    }
                }
            case "watchInfoUpdate":
                if let name = userInfo["name"] as? String,
                   let model = userInfo["model"] as? String,
                   let systemVersion = userInfo["systemVersion"] as? String,
                   let localizedModel = userInfo["localizedModel"] as? String {
                    try? SafeDefaults.store(.string(name), forKey: "watch_device_name")
                    try? SafeDefaults.store(.string(model), forKey: "watch_device_model")
                    try? SafeDefaults.store(.string(systemVersion), forKey: "watch_system_version")
                    try? SafeDefaults.store(.string(localizedModel), forKey: "watch_localized_model")
                    try? SafeDefaults.store(.date(Date()), forKey: "watch_info_last_updated")
                }
            default:
                print("Unknown background method: \(method)")
            }
        }
    }
}

/// iOS 26 on-device transcription through SpeechAnalyzer. Unlike
/// SFSpeechRecognizer's on-device mode, it does not depend on Siri or
/// Dictation being enabled in Settings: the language model is an asset the
/// app installs itself through AssetInventory. Used first on iOS 26; the
/// SFSpeechRecognizer path below remains for older systems and as a fallback.
@available(iOS 26, *)
@MainActor
enum SpeechAnalyzerTranscription {
    enum TranscriptionError: Error {
        case unsupportedLanguage(String)
        case timedOut
    }

    /// In-flight model downloads keyed by BCP-47 locale, so the pre-flight
    /// probe and the first transcribe() share one download.
    private static var installTasks: [String: Task<Void, Error>] = [:]

    static func requestedLanguage(_ language: String) -> String {
        let requested = language.isEmpty || language == "multi" ? "en" : language
        return Locale(identifier: requested).language.languageCode?.identifier ?? requested
    }

    /// Best locale for the app's (bare) language code: an installed model
    /// first, then any supported one, preferring the device locale in each.
    static func locale(for language: String) async -> Locale? {
        let wanted = requestedLanguage(language)
        let current = Locale.current.identifier(.bcp47)
        func pick(_ locales: [Locale]) -> Locale? {
            let matching = locales.filter { $0.language.languageCode?.identifier == wanted }
            return matching.first { $0.identifier(.bcp47) == current }
                ?? matching.sorted { $0.identifier(.bcp47) < $1.identifier(.bcp47) }.first
        }
        if let installed = pick(await SpeechTranscriber.installedLocales) { return installed }
        return pick(await SpeechTranscriber.supportedLocales)
    }

    static func isInstalled(_ locale: Locale) async -> Bool {
        await SpeechTranscriber.installedLocales.contains { $0.identifier(.bcp47) == locale.identifier(.bcp47) }
    }

    /// Installs the model for `locale` if it is not already on the device.
    /// Concurrent callers wait on the same download.
    static func ensureModel(for locale: Locale) async throws {
        // This app keeps one locale reservation; OS-installed assets remain OS-owned.
        for previous in await AssetInventory.reservedLocales where previous.identifier(.bcp47) != locale.identifier(.bcp47) {
            installTasks[previous.identifier(.bcp47)]?.cancel()
            installTasks[previous.identifier(.bcp47)] = nil
            _ = await AssetInventory.release(reservedLocale: previous)
        }
        _ = try await AssetInventory.reserve(locale: locale)
        if await isInstalled(locale) { return }
        let key = locale.identifier(.bcp47)
        let task: Task<Void, Error>
        if let existing = installTasks[key] {
            task = existing
        } else {
            task = Task {
                let transcriber = SpeechTranscriber(locale: locale, preset: .transcription)
                if let request = try await AssetInventory.assetInstallationRequest(supporting: [transcriber]) {
                    NSLog("[SpeechAnalyzer] downloading speech model for %@", key)
                    try await request.downloadAndInstall()
                    NSLog("[SpeechAnalyzer] speech model installed for %@", key)
                }
            }
            installTasks[key] = task
        }
        defer {
            if installTasks[key] == task { installTasks[key] = nil }
        }
        try await task.value
    }

    /// Whether transcription can run for `language`: the locale is supported
    /// and its model is installed, or finishes installing within
    /// `installWait`. A pending install continues, but reports not ready.
    /// The caller can offer setup/retry while captured audio stays retained.
    static func isAvailable(language: String, installWait: Double = 8) async -> Bool {
        guard SpeechTranscriber.isAvailable, let locale = await locale(for: language) else {
            NSLog("[SpeechAnalyzer] no supported locale for language %@", language)
            return false
        }
        if await isInstalled(locale) { return true }
        return await SpeechDeadline.run(seconds: installWait, operation: {
            do {
                try await ensureModel(for: locale)
                return await isInstalled(locale)
            } catch {
                NSLog("[SpeechAnalyzer] model install failed for %@: %@", locale.identifier(.bcp47), error.localizedDescription)
                return false
            }
        }, onTimeout: {
            // The shared install continues, but readiness must not claim success.
            false
        })
    }

    /// Transcribes a whole audio file (the Dart side writes 16 kHz mono WAV
    /// clips) and returns the text, empty when no speech was recognized.
    static func transcribe(fileURL: URL, language: String) async throws -> String {
        guard SpeechTranscriber.isAvailable, let locale = await locale(for: language) else {
            throw TranscriptionError.unsupportedLanguage(language)
        }
        let installed: Result<Void, Error> = await SpeechDeadline.run(seconds: 20, operation: {
            do {
                try await ensureModel(for: locale)
                return .success(())
            } catch {
                return .failure(error)
            }
        }, onTimeout: { .failure(TranscriptionError.timedOut) })
        try installed.get()

        let transcriber = SpeechTranscriber(locale: locale, preset: .transcription)
        let analyzer = SpeechAnalyzer(modules: [transcriber])
        let collector = Task { () throws -> String in
            var finalText = ""
            var volatileText = ""
            for try await result in transcriber.results {
                let text = String(result.text.characters)
                if result.isFinal {
                    finalText += text
                } else {
                    volatileText = text
                }
            }
            return finalText.isEmpty ? volatileText : finalText
        }
        let outcome: Result<String, Error> = await SpeechDeadline.run(seconds: 20, operation: {
            do {
                let file = try AVAudioFile(forReading: fileURL)
                if let lastSample = try await analyzer.analyzeSequence(from: file) {
                    try await analyzer.finalizeAndFinish(through: lastSample)
                } else {
                    await analyzer.cancelAndFinishNow()
                }
                return .success(try await collector.value.trimmingCharacters(in: .whitespacesAndNewlines))
            } catch {
                await analyzer.cancelAndFinishNow()
                collector.cancel()
                return .failure(error)
            }
        }, onTimeout: {
            collector.cancel()
            await analyzer.cancelAndFinishNow()
            return .failure(TranscriptionError.timedOut)
        })
        return try outcome.get()
    }
}

private enum SpeechRecognitionFailure: Error {
    case timedOut
}

class SpeechRecognitionHandler: NSObject {
    static func requestAuthorization() async -> SFSpeechRecognizerAuthorizationStatus {
        await withCheckedContinuation { continuation in
            SFSpeechRecognizer.requestAuthorization { continuation.resume(returning: $0) }
        }
    }

    
    func handle(_ call: FlutterMethodCall, result: @escaping FlutterResult) {
        let args = call.arguments as? [String: Any] ?? [:]
        let language = args["language"] as? String ?? "en-US"
        let preferAnalyzer = args["useSpeechAnalyzer"] as? Bool != false
        Task { @MainActor in
            let coordinator = coordinator(language: language, path: args["filePath"] as? String)
            switch call.method {
            case "onDeviceAvailable", "readiness", "prepareSpeech":
                var readiness = await coordinator.readiness(preferAnalyzer: preferAnalyzer)
                if call.method == "prepareSpeech", readiness.status == "permission_required" {
                    _ = await Self.requestAuthorization()
                    readiness = await coordinator.readiness(preferAnalyzer: preferAnalyzer)
                }
                result(call.method == "onDeviceAvailable" ? readiness.ready : readiness.wire)
            case "transcribe":
                guard args["filePath"] is String else {
                    result(FlutterError(code: "INVALID_ARGS", message: "Missing audio file", details: nil)); return
                }
                do { result(try await coordinator.transcribe(preferAnalyzer: preferAnalyzer)) }
                catch let error as LocalSpeechUnavailable {
                    let status = error.readiness.status
                    result(FlutterError(code: status == "permission_required" || status == "permission_denied" ? "UNAUTHORIZED" : "UNAVAILABLE",
                        message: "Selected local speech engine needs setup", details: error.wire))
                } catch SpeechRecognitionFailure.timedOut {
                    result(FlutterError(code: "RECOGNITION_TIMEOUT", message: "On-device recognition timed out", details: nil))
                } catch {
                    let native = error as NSError
                    result(FlutterError(code: "RECOGNITION_ERROR", message: native.localizedDescription,
                        details: ["nativeErrorDomain": native.domain, "nativeErrorCode": native.code]))
                }
            default: result(FlutterMethodNotImplemented)
            }
        }
    }

    @MainActor
    private func coordinator(language: String, path: String?) -> SpeechFallbackCoordinator {
        SpeechFallbackCoordinator(analyzerReady: {
            if #available(iOS 26, *) { return await SpeechAnalyzerTranscription.isAvailable(language: language) }
            return false
        }, legacyReady: {
            let permission = SFSpeechRecognizer.authorizationStatus()
            if permission != .authorized {
                return LocalSpeechReadiness(engine: "sfspeech", status: permission == .notDetermined ? "permission_required" : "permission_denied")
            }
            let available: Bool = await withCheckedContinuation { continuation in
                self.probeOnDeviceRecognition(language: language) { value in
                    continuation.resume(returning: value as? Bool ?? false)
                }
            }
            return LocalSpeechReadiness(engine: "sfspeech", status: available ? "ready" : "unavailable")
        }, analyze: {
            if #available(iOS 26, *), let path {
                return try await SpeechAnalyzerTranscription.transcribe(fileURL: URL(fileURLWithPath: path), language: language)
            }
            throw LocalSpeechUnavailable(readiness: LocalSpeechReadiness(engine: "speech_analyzer", status: "unavailable"))
        }, legacy: {
            guard let path else { throw LocalSpeechUnavailable(readiness: LocalSpeechReadiness(engine: "sfspeech", status: "unavailable")) }
            return try await withCheckedThrowingContinuation { continuation in
                self.transcribe(filePath: path, language: language) { continuation.resume(with: $0) }
            }
        })
    }

    /// Resolve the app's language setting to a locale whose recognizer can run
    /// on-device. The app passes bare language codes ("en"); on-device assets
    /// are installed per full locale ("en-US"), and a recognizer built from a
    /// bare code fails every request with kAFAssistantErrorDomain 1101 once
    /// `requiresOnDeviceRecognition` is set. Prefer the device's own locale
    /// when it matches the language (that is the model most likely to be
    /// installed), then any supported locale for that language.
    static func onDeviceRecognizer(for language: String) -> SFSpeechRecognizer? {
        let requested = language.isEmpty || language == "multi" ? "en" : language
        let requestedLocale = Locale(identifier: requested)
        let requestedLanguage = requestedLocale.languageCode ?? requested

        var candidates: [Locale] = []
        if requested.contains("-") || requested.contains("_") {
            candidates.append(requestedLocale)
        }
        if Locale.current.languageCode == requestedLanguage {
            candidates.append(Locale.current)
        }
        candidates.append(contentsOf: SFSpeechRecognizer.supportedLocales()
            .filter { $0.languageCode == requestedLanguage }
            .sorted { $0.identifier < $1.identifier })
        candidates.append(requestedLocale)

        var seen = Set<String>()
        for locale in candidates {
            guard seen.insert(locale.identifier).inserted else { continue }
            guard let recognizer = SFSpeechRecognizer(locale: locale) else { continue }
            if recognizer.isAvailable && recognizer.supportsOnDeviceRecognition {
                return recognizer
            }
        }
        return nil
    }

    /// Whether on-device recognition can actually run right now, checked by
    /// recognizing a short silent clip. `supportsOnDeviceRecognition` alone is
    /// not enough: with Siri and Dictation disabled in iOS Settings every
    /// request fails at run time with kLSRErrorDomain 201 while the recognizer
    /// still advertises on-device support. Reports true on "no speech" (1110,
    /// the expected outcome for silence) and false on any other error, so a
    /// caller never falls back onto a recognizer that cannot work.
    private func probeOnDeviceRecognition(language: String, result: @escaping FlutterResult) {
        guard let recognizer = SpeechRecognitionHandler.onDeviceRecognizer(for: language) else {
            result(false)
            return
        }
        guard let silence = SpeechRecognitionHandler.writeSilentWav(seconds: 0.6) else {
            result(false) // Unknown readiness is not a working recognizer.
            return
        }

        var finished = false
        var task: SFSpeechRecognitionTask?
        let finish: (Bool) -> Void = { value in
            guard !finished else { return }
            finished = true
            task?.cancel()
            try? FileManager.default.removeItem(at: silence)
            result(value)
        }

        let request = SFSpeechURLRecognitionRequest(url: silence)
        request.shouldReportPartialResults = false
        request.requiresOnDeviceRecognition = true
        task = recognizer.recognitionTask(with: request) { recognitionResult, error in
            DispatchQueue.main.async {
                if let error = error {
                    let nsError = error as NSError
                    let noSpeech = nsError.domain == "kAFAssistantErrorDomain" && nsError.code == 1110
                    if !noSpeech {
                        NSLog("[SpeechRecognition] on-device probe failed: %@ %ld %@", nsError.domain, nsError.code, error.localizedDescription)
                    }
                    finish(noSpeech)
                    return
                }
                if recognitionResult?.isFinal == true {
                    finish(true)
                }
            }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 5) {
            guard !finished else { return }
            finish(false) // A timed-out probe cannot attest readiness.
        }
    }

    /// 16 kHz mono 16-bit PCM WAV of silence, for probing the recognizer.
    static func writeSilentWav(seconds: Double) -> URL? {
        let sampleRate = 16000
        let sampleCount = CheckedIntegerConversion.int(Double(sampleRate) * seconds) ?? 0
        let dataSize = sampleCount * 2
        var data = Data(capacity: 44 + dataSize)
        func append<T: FixedWidthInteger>(_ value: T) {
            var little = value.littleEndian
            data.append(Data(bytes: &little, count: MemoryLayout<T>.size))
        }
        data.append(contentsOf: Array("RIFF".utf8)); append(UInt32(36 + dataSize))
        data.append(contentsOf: Array("WAVE".utf8))
        data.append(contentsOf: Array("fmt ".utf8)); append(UInt32(16)); append(UInt16(1)); append(UInt16(1))
        append(UInt32(sampleRate)); append(UInt32(sampleRate * 2)); append(UInt16(2)); append(UInt16(16))
        data.append(contentsOf: Array("data".utf8)); append(UInt32(dataSize))
        data.append(Data(count: dataSize))
        let url = FileManager.default.temporaryDirectory.appendingPathComponent("omi_speech_probe_\(UUID().uuidString).wav")
        do {
            try data.write(to: url)
            return url
        } catch {
            return nil
        }
    }

    private func transcribe(filePath: String, language: String, result: @escaping (Result<String, Error>) -> Void) {
        // Request authorization first
        SFSpeechRecognizer.requestAuthorization { authStatus in
            DispatchQueue.main.async {
                if authStatus != .authorized {
                    result(.failure(LocalSpeechUnavailable(readiness:
                        LocalSpeechReadiness(engine: "sfspeech", status: "permission_denied"))))
                    return
                }

                let fileUrl = URL(fileURLWithPath: filePath)

                guard let recognizer = SpeechRecognitionHandler.onDeviceRecognizer(for: language) else {
                    result(.failure(LocalSpeechUnavailable(readiness:
                        LocalSpeechReadiness(engine: "sfspeech", status: "unavailable"))))
                    return
                }

                let request = SFSpeechURLRecognitionRequest(url: fileUrl)
                // Partial results are kept so a task that never reports `isFinal`
                // (observed with on-device recognition on short clips) still
                // yields its best transcription instead of hanging the caller.
                request.shouldReportPartialResults = true
                request.requiresOnDeviceRecognition = true // Force on-device
                request.taskHint = .dictation
                if #available(iOS 16, *) {
                    request.addsPunctuation = true
                }

                // The Dart caller awaits exactly one reply per clip, and its polling
                // loop stays busy until that reply arrives — a task that never
                // completes would silently stop all further transcription. Reply
                // once, on the first of: final result, error, or timeout.
                var finished = false
                var latestText = ""
                var task: SFSpeechRecognitionTask?
                let finish: (Result<String, Error>) -> Void = { value in
                    guard !finished else { return }
                    finished = true
                    task?.cancel()
                    result(value)
                }

                task = recognizer.recognitionTask(with: request) { (recognitionResult, error) in
                    DispatchQueue.main.async {
                        if let recognitionResult = recognitionResult {
                            latestText = recognitionResult.bestTranscription.formattedString
                            if recognitionResult.isFinal {
                                finish(.success(latestText))
                                return
                            }
                        }
                        if let error = error {
                            let nsError = error as NSError
                            // 1110 = no speech in the clip; a partial transcription before the
                            // error is still the best answer for that clip. Only a failure that
                            // produced nothing is reported as an error.
                            if !latestText.isEmpty || (nsError.domain == "kAFAssistantErrorDomain" && nsError.code == 1110) {
                                finish(.success(latestText))
                            } else {
                                finish(.failure(nsError))
                            }
                        }
                    }
                }

                DispatchQueue.main.asyncAfter(deadline: .now() + 20) {
                    guard !finished else { return }
                    if latestText.isEmpty {
                        finish(.failure(SpeechRecognitionFailure.timedOut))
                    } else {
                        finish(.success(latestText))
                    }
                }
            }
        }
    }
}

/// Test-only branch: when each native step happened, and what the main thread does while it is stuck.
enum StartMeasure {
  private static let queue = DispatchQueue(label: "start-measure")
  private static var handle: FileHandle?
  private static var mainPort: mach_port_t = 0
  private static let lock = NSLock()
  private static var askedAt = 0.0
  private static var asked = false
  private static let frames = UnsafeMutablePointer<UInt>.allocate(capacity: 48)
  private static let pair = UnsafeMutablePointer<UInt>.allocate(capacity: 2)

  private static func now() -> Double { Double(clock_gettime_nsec_np(CLOCK_MONOTONIC)) / 1_000_000 }

  static func mark(_ event: String) {
    let at = Int64(Date().timeIntervalSince1970 * 1000)
    queue.async {
      if handle == nil {
        let url = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask)[0]
          .appendingPathComponent("start_measure_native.log")
        if !FileManager.default.fileExists(atPath: url.path) {
          FileManager.default.createFile(atPath: url.path, contents: nil,
            attributes: [.protectionKey: FileProtectionType.completeUntilFirstUserAuthentication])
        }
        handle = try? FileHandle(forWritingTo: url)
        _ = try? handle?.seekToEnd()
      }
      try? handle?.write(contentsOf: Data("\(at) \(getpid()) native \(event)\n".utf8))
    }
  }

  static func start() {
    mainPort = pthread_mach_thread_np(pthread_self())
    mark("process_start_ms=\((AppDelegate.processStartMicros() ?? 0) / 1000)")
    mark("did_finish_launching background=\(UIApplication.shared.applicationState == .background)")
    let thread = Thread { watch() }
    thread.qualityOfService = .userInteractive
    thread.start()
  }

  private static func watch() {
    let end = now() + 180_000
    var last = now(), stuck = false, nextSample = 0.0
    while now() < end {
      usleep(25_000)
      let t = now()
      if t - last > 500 {
        // The whole process stood still, not only the main thread.
        mark("process_paused_ms=\(Int(t - last))")
        lock.lock(); askedAt = t; lock.unlock()
      }
      last = t
      // One question at a time to the main thread; how long it stays unanswered is the stall.
      lock.lock()
      let silent = asked ? t - askedAt : 0
      let ask = !asked
      if ask { asked = true; askedAt = t }
      lock.unlock()
      if ask { DispatchQueue.main.async { lock.lock(); asked = false; lock.unlock() } }
      if silent > 250 {
        if !stuck { stuck = true; nextSample = t; mark("main_stuck_begin ago_ms=\(Int(silent))") }
        if t >= nextSample { nextSample = t + 500; mark("main_stuck_at \(sample())") }
      } else if stuck {
        stuck = false
        mark("main_stuck_end")
      }
    }
  }

  private static func sample() -> String {
    var count = 0
    var state = arm_thread_state64_t()
    var size = mach_msg_type_number_t(MemoryLayout<arm_thread_state64_t>.size / MemoryLayout<natural_t>.size)
    guard thread_suspend(mainPort) == KERN_SUCCESS else { return "not_suspended" }
    // No allocation until the main thread runs again: it may hold the allocator's lock.
    let read = withUnsafeMutablePointer(to: &state) {
      $0.withMemoryRebound(to: natural_t.self, capacity: Int(size)) {
        thread_get_state(mainPort, thread_state_flavor_t(ARM_THREAD_STATE64), $0, &size)
      }
    }
    if read == KERN_SUCCESS {
      frames[0] = UInt(state.__pc); frames[1] = UInt(state.__lr); count = 2
      var fp = UInt(state.__fp)
      while count < 48, fp != 0, fp % 8 == 0 {
        var copied: vm_size_t = 0
        guard vm_read_overwrite(mach_task_self_, vm_address_t(fp), 16, vm_address_t(UInt(bitPattern: pair)), &copied) == KERN_SUCCESS,
              pair[1] != 0 else { break }
        frames[count] = pair[1]; count += 1
        guard pair[0] > fp else { break }
        fp = pair[0]
      }
    }
    thread_resume(mainPort)
    return (0..<count).map { i -> String in
      let address = frames[i] & 0x0000_000F_FFFF_FFFF
      var info = Dl_info()
      guard dladdr(UnsafeRawPointer(bitPattern: address), &info) != 0, let base = info.dli_fbase else { return "?" }
      let image = info.dli_fname.map { String(cString: $0).split(separator: "/").last.map(String.init) ?? "?" } ?? "?"
      let name = info.dli_sname.map { String(cString: $0) } ?? "-"
      return "\(image)+0x\(String(address - UInt(bitPattern: base), radix: 16)):\(name.prefix(90))"
    }.joined(separator: " < ")
  }
}

// Native lifecycle breadcrumbs must work even when no Dart isolate is running.
enum OmiBluetoothLaunchDiagnostics {
  static var enabled: Bool {
    UserDefaults.standard.object(forKey: "omi_ble_native_restore_enabled") as? Bool ?? true
  }

  private struct Session: Codable {
    var state: String
    var endedCleanly: Bool
  }

  private static let files = FileManager.default
  private static let sentinel = files.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
    .appendingPathComponent("omi_ios_lifecycle.json")

  static func start() {
    guard enabled else {
      try? files.removeItem(at: sentinel)
      return
    }
    if let data = try? Data(contentsOf: sentinel),
       let previous = try? JSONDecoder().decode(Session.self, from: data) {
      log("previous_session state=\(previous.state) ended_cleanly=\(previous.endedCleanly)")
    } else {
      log("previous_session state=unknown ended_cleanly=unknown")
    }
    record("launch")
  }

  private static var recordedAudioDrop = false

  static func recordAudioDropBeforeFlutter() {
    // Core Bluetooth delivers these callbacks on the main queue. Record once per process.
    guard enabled, !recordedAudioDrop else { return }
    recordedAudioDrop = true
    log("audio_dropped_before_flutter")
  }

  /// Dart's SharedPreferences key ("flutter." prefix). A background relaunch has no Flutter scene; a
  /// question native could not keep (nobody signed in, no audio, or the file write failed) is counted
  /// here and Dart reports the count once its engine runs.
  static let buttonTapsBeforeFlutterKey = "flutter.pendantButtonTapsBeforeFlutter"

  static func recordButtonTapBeforeFlutter() {
    let defaults = UserDefaults.standard
    let count = defaults.integer(forKey: buttonTapsBeforeFlutterKey)
    guard count < 50 else { return }
    try? SafeDefaults.store(.int(count + 1), forKey: buttonTapsBeforeFlutterKey, in: defaults)
    if count == 0 { log("button_tap_dropped_before_flutter") }
  }

  static func record(_ event: String) {
    guard enabled else { return }
    if ["launch", "restore_launch", "background", "foreground", "terminate"].contains(event) {
      do {
        try files.createDirectory(at: sentinel.deletingLastPathComponent(), withIntermediateDirectories: true)
        let data = try JSONEncoder().encode(Session(state: event, endedCleanly: event == "terminate"))
        try data.write(to: sentinel, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
      } catch {
        log("session_marker_write_failed")
      }
    }
    log(event)
  }

  private static func log(_ message: String) {
    NSLog("[OmiLifecycle] %@", message)
    appendToSharedLog(type: "ios_lifecycle", message: message)
  }

  // Also available before Flutter has registered its method channel.
  static func appendToSharedLog(type: String, message: String) {
    guard UserDefaults.standard.bool(forKey: "flutter.devLogsToFileEnabled") else { return }
    let timestamp = ISO8601DateFormatter().string(from: Date())
    let day = timestamp.prefix(10).replacingOccurrences(of: "-", with: "")
    let url = files.urls(for: .documentDirectory, in: .userDomainMask)[0]
      .appendingPathComponent("omi_debug_\(day)_ios_lifecycle.log")
    let previous = (try? Data(contentsOf: url)) ?? Data()
    guard var line = try? SafeJSON.data(withJSONObject: [
      "timestamp": timestamp, "level": "EVENT", "type": type, "message": message,
    ]) else { return }
    line.append(0x0A)
    // This stream has one native writer and its own rotation boundary.
    let contents = previous.count + line.count <= 64 * 1024 ? previous + line : line
    try? contents.write(to: url, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
  }
}

/// `AVAudioSession.sharedInstance()` as the voice-note channel's backend.
final class OmiSharedAudioSessionBackend: OmiVoiceNoteSessionBackend {
    typealias Snapshot = (AVAudioSession.Category, AVAudioSession.Mode, AVAudioSession.CategoryOptions)

    private var session: AVAudioSession { AVAudioSession.sharedInstance() }

    func snapshot() -> Snapshot { (session.category, session.mode, session.categoryOptions) }

    var isPlayAndRecord: Bool { session.category == .playAndRecord }

    func configureForBluetooth() throws {
        try session.setCategory(
            .playAndRecord,
            mode: .default,
            options: [.allowBluetooth, .allowBluetoothA2DP, .defaultToSpeaker]
        )
        try session.setActive(true)
    }

    func deactivate(restoring snapshot: Snapshot) throws {
        try session.setActive(false, options: .notifyOthersOnDeactivation)
        try session.setCategory(snapshot.0, mode: snapshot.1, options: snapshot.2)
    }
}
