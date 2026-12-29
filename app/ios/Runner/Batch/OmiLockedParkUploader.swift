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

    static func receipt(status: Int, body: Data, sha256: String) -> [String: Any]? {
        guard status == 202 || status == 200,
              let json = try? JSONSerialization.jsonObject(with: body) as? [String: Any],
              json["status"] as? String != "kept_on_device", json["reason_code"] as? String != "keep_on_device",
              let job = json["job_id"] as? String, !job.isEmpty else { return nil }
        return ["syncJobId": job, "sha256": sha256, "uploadedAt": CheckedIntegerConversion.epochMs() / 1000]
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
                try SafeJSON.data(withJSONObject: receipt).write(to: file.appendingPathExtension("uploaded.json"), options: .atomic)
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
