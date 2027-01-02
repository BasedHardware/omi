import CryptoKit
import Foundation

/// Uploads sealed cuts while native owns them. Only the WAL poller can
/// release audio. Task descriptions survive an OS background-session relaunch.
///
/// A cut without a receipt is retried until the park ends, one cut at a time and with
/// growing delays. Whatever is left then belongs to the Dart intake.
final class OmiLockedParkUploader: NSObject, URLSessionDataDelegate, @unchecked Sendable {
    typealias TokenProvider = (_ uid: String, _ forceRefresh: Bool, _ completion: @escaping (String?) -> Void) -> Void

    static let shared = OmiLockedParkUploader()
    static let identifier = "com.omi.locked-park.upload"
    static let maxRetries = 8
    static let maxRetryDelay: TimeInterval = 15 * 60

    /// A current Firebase ID token for `uid`, nil when that account is not signed in or no token
    /// could be fetched. Set once at launch. Without it the token Dart passed at park entry is used,
    /// which expires within the hour.
    var tokenProvider: TokenProvider?

    private struct Cut {
        let file: URL
        let config: [String: Any]
        var retries = 0
        var refreshedToken = false
        var needsRefresh = false
    }

    private let io = DispatchQueue(label: "com.omi.locked-park.upload", qos: .utility)
    private let defaults: UserDefaults
    private let configuration: URLSessionConfiguration
    private let directory: URL?
    private let retryBase: TimeInterval

    // All state below is confined to `io`.
    private var responses: [Int: Data] = [:]
    private var backgroundCompletion: (() -> Void)?
    private var parkGeneration = 0
    private var cuts: [String: Cut] = [:]
    private var retryQueue: [String] = []
    private var retrying: String?
    private var retryArmed = false
    private var failures = 0
    private var notUploaded: [String: Int] = [:]
    private lazy var session: URLSession = {
        let delegate = OperationQueue()
        delegate.maxConcurrentOperationCount = 1
        delegate.underlyingQueue = io
        return URLSession(configuration: configuration, delegate: self, delegateQueue: delegate)
    }()

    init(defaults: UserDefaults = .standard,
         configuration: URLSessionConfiguration = OmiLockedParkUploader.backgroundConfiguration(),
         directory: URL? = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask).first,
         retryBase: TimeInterval = 30) {
        self.defaults = defaults
        self.configuration = configuration
        self.directory = directory
        self.retryBase = retryBase
    }

    static func backgroundConfiguration() -> URLSessionConfiguration {
        let config = URLSessionConfiguration.background(withIdentifier: identifier)
        config.isDiscretionary = false
        config.sessionSendsLaunchEvents = true
        config.allowsCellularAccess = true
        config.timeoutIntervalForResource = 3600
        return config
    }

    /// Cuts that native gave up on, by reason, since launch.
    var notUploadedCounts: [String: Int] { io.sync { notUploaded } }

    func reconnect(_ completion: @escaping () -> Void) {
        io.async {
            self.backgroundCompletion = completion
            _ = self.session
        }
    }

    func urlSessionDidFinishEvents(forBackgroundURLSession session: URLSession) {
        if let completion = backgroundCompletion {
            backgroundCompletion = nil
            DispatchQueue.main.async { completion() }
        }
    }

    static func digest(_ data: Data) -> String {
        SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }

    /// Version 1 is shared with NativeBatchUploadState. Only job receipts carry the legacy poll keys.
    static func receipt(status: Int, body: Data, sha256: String,
                        nowMs: Int64 = CheckedIntegerConversion.epochMs()) -> [String: Any]? {
        let parsed = try? JSONSerialization.jsonObject(with: body) as? [String: Any]
        let json = parsed ?? [:]
        let detail = json["detail"] as? [String: Any]
        let reason = (json["code"] ?? detail?["code"] ?? json["reason_code"]) as? String
        let phase = json["status"] as? String
        var value: [String: Any] = ["schema_version": 1, "sha256": sha256]
        func answer(_ state: String, _ why: String? = nil) -> [String: Any] {
            value["state"] = state
            value["reason"] = why
            return value
        }
        func waitFor(_ why: String, _ delay: Int64) -> [String: Any] {
            value["next_attempt_at_ms"] = nowMs + delay
            return answer("waitingServer", why)
        }
        let job = (json["job_id"] as? String).flatMap {
            $0.range(of: #"^[a-zA-Z0-9_-]{1,256}\z"#, options: .regularExpression) == nil ? nil : $0
        }
        if status == 409 || phase == "privacy_blocked" {
            if reason?.hasSuffix("_privacy_blocked") == true || reason == "privacy_blocked" || phase == "privacy_blocked" {
                return answer("needsUser", "privacyBlocked")
            }
            switch reason {
            case "sync_content_in_progress":
                value["job_id"] = job
                return waitFor("contentInProgress", min(30_000, max(1_000, json["poll_after_ms"] as? Int64 ?? 30_000)))
            case "record_capture_conflict": return waitFor("recordCaptureConflict", 86_400_000)
            case "record_capture_byok_conflict": return waitFor("byokConflict", 86_400_000)
            default: return waitFor("unknownAnswer", 86_400_000)
            }
        }
        if status == 503 && reason == "record_capture_pending" {
            let seconds = json["retry_after_seconds"] as? Int64 ?? 30
            return waitFor("recordCapturePending", (1...Int64(Int32.max)).contains(seconds) ? seconds * 1000 : 30_000)
        }
        guard parsed != nil, status == 200 || status == 202 else { return nil }
        let result = json["result"] as? [String: Any]
        let kept = ["keep_on_device", "kept_on_device"]
        let codes = [phase, reason, json["reason_code"] as? String, result?["reason_code"] as? String]
        if codes.compactMap({ $0 }).contains(where: kept.contains) {
            return answer("phoneOnly", "keptForAllowance")
        }
        if status == 202 || phase == "processing" || (json.count == 1 && job != nil) {
            guard let job else { return nil }
            value["job_id"] = job
            value["syncJobId"] = job
            value["uploadedAt"] = nowMs / 1000
            return answer("serverProcessing")
        }
        func clean(_ obj: [String: Any]) -> Bool {
            if let field = obj["held_audio"], !(field is NSNull) {
                guard let held = field as? NSNumber, CFGetTypeID(held) == CFBooleanGetTypeID(),
                      !held.boolValue else { return false }
            }
            if let field = obj["failed_segments"] {
                guard let failed = field as? NSNumber, CFGetTypeID(failed) != CFBooleanGetTypeID(),
                      failed == 0 else { return false }
            }
            return (obj["error"] == nil || obj["error"] is NSNull) &&
                (obj["errors"] == nil || (obj["errors"] as? [Any])?.isEmpty == true)
        }
        let completed = phase == "completed" || phase == "synced"
        guard completed || json["status"] == nil, clean(json),
              json["result"] == nil || json["result"] is NSNull || result != nil,
              result.map(clean) ?? true else { return nil }
        if json["reason_code"] as? String == "conversation_deleted" || result?["reason_code"] as? String == "conversation_deleted" {
            return answer("settledUnproved", "conversationDeleted")
        }
        let outer = json["audio_disposition"], inner = result?["audio_disposition"]
        if let outer, let inner, (outer as? NSObject)?.isEqual(inner) != true { return nil }
        switch outer ?? inner {
        case "stored" as String:
            value["proof_digest"] = sha256
            return answer("serverConfirmed")
        case "covered" as String: return answer("settledUnproved", "covered")
        case "silence_proved" as String: return answer("settledUnproved", "silenceProved")
        case "unproved" as String, is NSNull: return answer("settledUnproved", "noDisposition")
        case nil where completed || (json["new_memories"] is [Any] && json["updated_memories"] is [Any]):
            return answer("settledUnproved", "noDisposition")
        default: return nil
        }
    }

    func enqueue(_ file: URL, config: [String: Any]) {
        io.async {
            let name = file.lastPathComponent
            self.cuts[name] = Cut(file: file, config: config)
            self.start(name)
        }
    }

    /// The park is over. Transfers already running may still earn a receipt, but nothing new
    /// starts: not a retry, and not a cut whose token is still being fetched.
    func endPark() {
        io.async { self.retire() }
    }

    private func retire() {
        parkGeneration += 1
        cuts.removeAll()
        retryQueue.removeAll()
        retrying = nil
        retryArmed = false
        failures = 0
    }

    private func blocker(_ config: [String: Any]) -> String? {
        guard let uid = config["uid"] as? String, defaults.string(forKey: "flutter.uid") == uid else { return "owner" }
        if defaults.bool(forKey: "flutter.batchModeEnabled") { return "batch_mode" }
        if defaults.bool(forKey: "flutter.onDeviceOverflowActive") { return "on_device" }
        if defaults.object(forKey: "flutter.autoSyncOfflineRecordings") as? Bool == false { return "auto_sync_off" }
        if defaults.string(forKey: "flutter.customSttConfig") != config["sttSnapshot"] as? String { return "stt_changed" }
        return nil
    }

    private func endpoint(_ config: [String: Any]) -> URL? {
        guard let base = config["apiBaseUrl"] as? String, let url = URL(string: base), url.scheme == "https",
              var target = URLComponents(url: url.appendingPathComponent("v2/sync-local-files"),
                                         resolvingAgainstBaseURL: false) else { return nil }
        if let recording = config["recordingSessionId"] as? String, !recording.isEmpty {
            target.queryItems = [URLQueryItem(name: "recording_session_id", value: recording)]
        }
        return target.url
    }

    private func start(_ name: String) {
        guard let cut = cuts[name], let uid = cut.config["uid"] as? String else { return giveUp(name, "config") }
        if let reason = blocker(cut.config) { return giveUp(name, reason) }
        guard let endpoint = endpoint(cut.config) else { return giveUp(name, "config") }
        let generation = parkGeneration
        guard let tokenProvider else {
            return send(name, to: endpoint, token: cut.config["token"] as? String)
        }
        tokenProvider(uid, cut.needsRefresh) { token in
            self.io.async {
                // The park may have ended while the token was on its way; Dart owns the cut then.
                guard self.parkGeneration == generation, self.cuts[name] != nil else { return }
                self.send(name, to: endpoint, token: token)
            }
        }
    }

    private func send(_ name: String, to endpoint: URL, token: String?) {
        guard let cut = cuts[name] else { return }
        let config = cut.config
        // Settings and the account can change during a token fetch.
        if let reason = blocker(config) { return giveUp(name, reason) }
        guard let token, !token.isEmpty else {
            return tokenProvider == nil ? giveUp(name, "no_token") : retryLater(name, "no_token")
        }
        cuts[name]?.needsRefresh = false
        let boundary = UUID().uuidString
        let bodyFile = Self.bodyFile(name)
        do {
            let bytes = try Data(contentsOf: cut.file)
            var body = Data("--\(boundary)\r\nContent-Disposition: form-data; name=\"files\"; filename=\"\(name)\"\r\nContent-Type: application/octet-stream\r\n\r\n".utf8)
            body.append(bytes)
            body.append(Data("\r\n--\(boundary)--\r\n".utf8))
            try body.write(to: bodyFile, options: .atomic)
            var request = URLRequest(url: endpoint)
            request.httpMethod = "POST"
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
            request.setValue("multipart/form-data; boundary=\(boundary)", forHTTPHeaderField: "Content-Type")
            request.setValue("ios", forHTTPHeaderField: "X-App-Platform")
            request.setValue(config["deviceIdHash"] as? String, forHTTPHeaderField: "X-Device-Id-Hash")
            if config["phoneFirst"] as? Bool == true { request.setValue("1", forHTTPHeaderField: "X-Omi-Phone-First") }
            // omi-perf-allow: swift-sync-json-on-main -- runs on `io`
            if let location = config["geolocation"], let json = try? SafeJSON.data(withJSONObject: location) {
                request.setValue(String(data: json, encoding: .utf8), forHTTPHeaderField: "X-Omi-Conversation-Geolocation")
            }
            let task = session.uploadTask(with: request, fromFile: bodyFile)
            task.taskDescription = name + ":" + Self.digest(bytes)
            task.resume()
        } catch {
            giveUp(name, "file")
        }
    }

    /// Leaves the file on disk for the Dart intake.
    private func giveUp(_ name: String, _ reason: String) {
        cuts[name] = nil
        notUploaded[reason, default: 0] += 1
        NSLog("[LockedPark] cut not uploaded natively, retaining local audio: \(reason) (\(notUploaded[reason] ?? 0) since launch)")
        settled(name)
    }

    private func retryLater(_ name: String, _ reason: String) {
        guard let cut = cuts[name] else { return }
        guard cut.retries < Self.maxRetries else { return giveUp(name, "retries_exhausted_" + reason) }
        cuts[name]?.retries += 1
        // Cuts that fail together are one outage, not several.
        if failures == 0 || retrying == name { failures += 1 }
        retryQueue.append(name)
        settled(name)
    }

    /// `name` is no longer in flight; the next waiting cut may take its turn.
    private func settled(_ name: String) {
        if retrying == name { retrying = nil }
        guard !retryArmed, retrying == nil, !retryQueue.isEmpty else { return }
        retryArmed = true
        let generation = parkGeneration
        let delay = failures == 0 ? 0 : min(retryBase * pow(2, Double(failures - 1)), Self.maxRetryDelay)
        io.asyncAfter(deadline: .now() + delay) {
            guard self.parkGeneration == generation else { return }
            self.retryArmed = false
            guard !self.retryQueue.isEmpty else { return }
            let next = self.retryQueue.removeFirst()
            self.retrying = next
            self.start(next)
        }
    }

    private static func bodyFile(_ name: String) -> URL {
        FileManager.default.temporaryDirectory.appendingPathComponent(name + ".multipart")
    }

    // Serialized behind enqueue. A concurrent foreground scan cannot start
    // a second transport while a background task still owns the file.
    func release(_ names: Set<String>, completion: @escaping () -> Void) {
        io.async {
            self.retire()
            self.session.getAllTasks { tasks in
                for task in tasks {
                    if let name = task.taskDescription?.components(separatedBy: ":").first, names.contains(name) {
                        task.cancel()
                    }
                }
                DispatchQueue.main.async { completion() }
            }
        }
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
        if (responses[dataTask.taskIdentifier]?.count ?? 0) < 65_536 {
            responses[dataTask.taskIdentifier, default: Data()].append(data)
        }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: Error?) {
        let body = responses.removeValue(forKey: task.taskIdentifier) ?? Data()
        guard let parts = task.taskDescription?.components(separatedBy: ":"), parts.count == 2, let directory else { return }
        let name = parts[0]
        // Before the outcome: a retry writes this same body file again.
        try? FileManager.default.removeItem(at: Self.bodyFile(name))
        let status = (task.response as? HTTPURLResponse)?.statusCode ?? 0
        let file = directory.appendingPathComponent(name)
        if error == nil, let receipt = Self.receipt(status: status, body: body, sha256: parts[1]) {
            failures = 0
            guard FileManager.default.fileExists(atPath: file.path) else { return giveUp(name, "file") }
            do {
                guard Self.digest(try Data(contentsOf: file)) == parts[1] else { return giveUp(name, "bytes_changed") }
                let suffix = receipt["syncJobId"] == nil ? "custody.json" : "uploaded.json"
                try SafeJSON.data(withJSONObject: receipt).write(to: file.appendingPathExtension(suffix), options: .atomic)
                if receipt["state"] as? String == "phoneOnly" { return giveUp(name, "kept_or_no_job") }
                cuts[name] = nil
                settled(name)
            } catch {
                giveUp(name, "receipt_write")
            }
            return
        }
        // After a relaunch or handback native no longer tracks the cut: Dart retries it.
        guard let cut = cuts[name] else { return }
        if error != nil || status == 0 {
            retryLater(name, "network")
        } else if status == 401, tokenProvider != nil, !cut.refreshedToken {
            cuts[name]?.refreshedToken = true
            cuts[name]?.needsRefresh = true
            start(name)
        } else if status == 408 || status == 429 || status >= 500 {
            retryLater(name, "http_\(status)")
        } else {
            giveUp(name, status == 200 || status == 202 ? "kept_or_no_job" : "http_\(status)")
        }
    }
}
