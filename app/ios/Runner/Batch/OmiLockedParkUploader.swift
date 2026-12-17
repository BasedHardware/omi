import CryptoKit
import Foundation

/// A single attempt while native owns a sealed cut. Only the WAL poller can
/// release audio. Task descriptions survive an OS background-session relaunch.
final class OmiLockedParkUploader: NSObject, URLSessionDataDelegate, @unchecked Sendable {
    static let shared = OmiLockedParkUploader()
    static let identifier = "com.omi.locked-park.upload"
    private let io = DispatchQueue(label: "com.omi.locked-park.upload", qos: .utility)
    private var responses: [Int: Data] = [:]
    private var backgroundCompletion: (() -> Void)?
    private lazy var session: URLSession = {
        let config = URLSessionConfiguration.background(withIdentifier: Self.identifier)
        config.timeoutIntervalForResource = 140
        let delegate = OperationQueue()
        delegate.maxConcurrentOperationCount = 1
        delegate.underlyingQueue = io
        return URLSession(configuration: config, delegate: self, delegateQueue: delegate)
    }()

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
            let defaults = UserDefaults.standard
            guard let uid = config["uid"] as? String, defaults.string(forKey: "flutter.uid") == uid,
                  !defaults.bool(forKey: "flutter.batchModeEnabled"),
                  !defaults.bool(forKey: "flutter.onDeviceOverflowActive"),
                  defaults.object(forKey: "flutter.autoSyncOfflineRecordings") as? Bool != false,
                  defaults.string(forKey: "flutter.customSttConfig") == config["sttSnapshot"] as? String,
                  let token = config["token"] as? String, !token.isEmpty,
                  let base = config["apiBaseUrl"] as? String, let url = URL(string: base),
                  url.scheme == "https", let recording = config["recordingSessionId"] as? String,
                  var target = URLComponents(url: url.appendingPathComponent("v2/sync-local-files"),
                                             resolvingAgainstBaseURL: false) else { return }
            target.queryItems = [URLQueryItem(name: "recording_session_id", value: recording)]
            guard let endpoint = target.url else { return }
            let boundary = UUID().uuidString
            let bodyFile = Self.bodyFile(file.lastPathComponent)
            do {
                let bytes = try Data(contentsOf: file)
                var body = Data("--\(boundary)\r\nContent-Disposition: form-data; name=\"files\"; filename=\"\(file.lastPathComponent)\"\r\nContent-Type: application/octet-stream\r\n\r\n".utf8)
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
                if let location = config["geolocation"], let json = try? SafeJSON.data(withJSONObject: location) {
                    request.setValue(String(data: json, encoding: .utf8), forHTTPHeaderField: "X-Omi-Conversation-Geolocation")
                }
                let task = self.session.uploadTask(with: request, fromFile: bodyFile)
                task.taskDescription = file.lastPathComponent + ":" + Self.digest(bytes)
                task.resume()
            } catch {
                NSLog("[LockedPark] upload preparation failed, retaining local audio")
            }
        }
    }

    private static func bodyFile(_ name: String) -> URL {
        FileManager.default.temporaryDirectory.appendingPathComponent(name + ".multipart")
    }

    // Serialized behind enqueue. A concurrent foreground scan cannot start
    // a second transport while a background task still owns the file.
    func release(_ names: Set<String>, completion: @escaping () -> Void) {
        io.async {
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
        guard let parts = task.taskDescription?.components(separatedBy: ":"), parts.count == 2,
              let dir = FileManager.default.urls(for: .documentDirectory, in: .userDomainMask).first else { return }
        defer { try? FileManager.default.removeItem(at: Self.bodyFile(parts[0])) }
        let file = dir.appendingPathComponent(parts[0])
        guard error == nil, let status = (task.response as? HTTPURLResponse)?.statusCode,
              let receipt = Self.receipt(status: status, body: body, sha256: parts[1]),
              FileManager.default.fileExists(atPath: file.path) else { return }
        do {
            try SafeJSON.data(withJSONObject: receipt).write(to: file.appendingPathExtension("uploaded.json"), options: .atomic)
        } catch {
            NSLog("[LockedPark] receipt write failed, retaining local audio")
        }
    }
}
