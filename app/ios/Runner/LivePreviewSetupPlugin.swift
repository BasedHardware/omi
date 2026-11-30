import Flutter
import Network
import Speech
import UIKit

/// Setup requests come from visible UI or a previously opted-in foreground retry.
@MainActor
final class LivePreviewSetupPlugin {
    private let channel: FlutterMethodChannel
    private var installing = false

    init(messenger: FlutterBinaryMessenger) {
        channel = FlutterMethodChannel(name: "com.omi/live_preview_setup", binaryMessenger: messenger)
        channel.setMethodCallHandler { [weak self] call, reply in
            guard let self else { reply(nil); return }
            self.handle(call, reply: reply)
        }
    }

    private func handle(_ call: FlutterMethodCall, reply: @escaping FlutterResult) {
        switch call.method {
        case "permission":
            reply(Self.wireStatus(SFSpeechRecognizer.authorizationStatus()))
        case "requestPermission":
            Task { @MainActor in
                var status = SFSpeechRecognizer.authorizationStatus()
                if status == .notDetermined {
                    status = await SpeechRecognitionHandler.requestAuthorization()
                }
                reply(Self.wireStatus(status))
            }
        case "openSettings":
            guard let url = URL(string: UIApplication.openSettingsURLString) else { reply(false); return }
            UIApplication.shared.open(url, options: [:]) { reply($0) }
        case "installAsset":
            guard #available(iOS 26, *), SpeechTranscriber.isAvailable else { reply("complete"); return }
            guard !installing else { reply("deferred"); return }
            let language = (call.arguments as? [String: Any])?["language"] as? String ?? "multi"
            installing = true
            Task { @MainActor in
                defer { installing = false }
                do {
                    reply(try await Self.installAsset(language: language) ? "complete" : "deferred")
                } catch {
                    reply("deferred")
                }
            }
        default:
            reply(FlutterMethodNotImplemented)
        }
    }

    private static func wireStatus(_ status: SFSpeechRecognizerAuthorizationStatus) -> String {
        switch status {
        case .notDetermined: return "notDetermined"
        case .authorized: return "authorized"
        case .denied, .restricted: return "blocked"
        @unknown default: return "blocked"
        }
    }

    private static func allowsDownload(_ path: NWPath) -> Bool {
        path.status == .satisfied && path.usesInterfaceType(.wifi)
            && !path.usesInterfaceType(.cellular) && !path.isExpensive && !path.isConstrained
    }

    @available(iOS 26, *)
    private static func installAsset(language: String) async throws -> Bool {
        // Apple's Speech Recognition permission applies to SFSpeechRecognizer.
        // SpeechAnalyzer assets and inference are independent of that authorization.
        let locale = Locale.current
        let code = LivePreviewSelection.languageCode(language, deviceLanguage: locale.language.languageCode?.identifier)
        let installed = await SpeechTranscriber.installedLocales.map { $0.identifier(.bcp47) }
        let supported = await SpeechTranscriber.supportedLocales.map { $0.identifier(.bcp47) }
        let device = locale.identifier(.bcp47)
        let pick = LivePreviewSelection.pickLocale(code: code, installed: installed, supported: supported, device: device)
        guard pick.reason == "locale_asset_missing" else { return true }

        // Use the app's default path. A Wi-Fi-filtered monitor could report Wi-Fi
        // available while the default route is cellular.
        let monitor = NWPathMonitor()
        let (paths, updates) = AsyncStream<NWPath>.makeStream()
        monitor.pathUpdateHandler = { updates.yield($0) }
        monitor.start(queue: .main)
        defer { monitor.cancel(); updates.finish() }
        let timeout = Task {
            try await Task.sleep(for: .seconds(3))
            updates.finish()
        }
        defer { timeout.cancel() }

        var iterator = paths.makeAsyncIterator()
        guard let firstPath = await iterator.next(), allowsDownload(firstPath),
              allowsDownload(monitor.currentPath) else { return false }
        timeout.cancel()

        let supportedPick = LivePreviewSelection.pickLocale(code: code, installed: supported, supported: [], device: device)
        guard let identifier = supportedPick.locale else { return true }
        let target = Locale(identifier: identifier)
        let transcriber = AnalyzerPreviewSession.transcriber(for: target)
        guard let request = try await AssetInventory.assetInstallationRequest(supporting: [transcriber]) else {
            return true
        }
        // AssetInventory does not expose a network policy. Check again after
        // the async request and cancel both the request and task if Wi-Fi drops.
        guard allowsDownload(monitor.currentPath) else { return false }
        let download = Task { try await request.downloadAndInstall() }
        let watch = Task {
            for await path in paths where !allowsDownload(path) {
                request.progress.cancel()
                download.cancel()
                break
            }
        }
        defer { watch.cancel() }
        try await download.value
        return !download.isCancelled
    }
}
