import Foundation

// Owns the ChatGPT share path: JSONL to `codex app-server` running in the sandboxed share helper.
// Every tool, command and file request from Codex is declined; only explicit user text is sent.

enum CoachCodexError: LocalizedError, Equatable {
  case codexNotInstalled
  case helperMissing
  case notRunning
  case server(String)
  case loginFailed(String)
  case turnFailed(String)

  var errorDescription: String? {
    switch self {
    case .codexNotInstalled: "Install the standalone Codex app or CLI to share with ChatGPT."
    case .helperMissing: "The share helper is missing from this build."
    case .notRunning: "Codex stopped. Try again."
    case .server(let message): "Codex returned an error: \(message)"
    case .loginFailed(let message): "ChatGPT sign-in did not finish: \(message)"
    case .turnFailed(let message): "ChatGPT did not answer: \(message)"
    }
  }
}

/// JSON-RPC over the stdio of the sandboxed share helper, which runs the official
/// `codex app-server`. Only text the user confirmed in the share sheet is sent. Every
/// approval request is declined: Codex may answer, never act.
actor CoachCodexClient {
  struct Account: Equatable, Sendable {
    let email: String?
  }

  private var process: Process?
  private var input: FileHandle?
  private var buffer = Data()
  private var nextId = 1
  private var pending: [Int: CheckedContinuation<Data, Error>] = [:]
  private var loginWaiters: [String: CheckedContinuation<Void, Error>] = [:]
  private var turnText: [String: String] = [:]
  private var turnWaiters: [String: CheckedContinuation<String, Error>] = [:]
  private var onDelta: (@Sendable (String) -> Void)?

  static var standaloneCodexURL: URL? {
    let link = FileManager.default.homeDirectoryForCurrentUser
      .appendingPathComponent(".codex/packages/standalone/current/bin/codex")
    let resolved = link.resolvingSymlinksInPath()
    // shortcut: only the standalone install is inside the helper's read-only exception; add others when needed.
    guard resolved.path.contains("/.codex/packages/"), FileManager.default.isExecutableFile(atPath: resolved.path)
    else { return nil }
    return resolved
  }

  static var helperURL: URL {
    Bundle.main.bundleURL.appendingPathComponent("Contents/Helpers/OmiCoachShareHelper")
  }

  var isRunning: Bool { process?.isRunning ?? false }

  // MARK: - Lifecycle

  func start() async throws -> Account? {
    if !isRunning {
      guard let codex = Self.standaloneCodexURL else { throw CoachCodexError.codexNotInstalled }
      guard FileManager.default.isExecutableFile(atPath: Self.helperURL.path) else {
        throw CoachCodexError.helperMissing
      }
      try launch(codex: codex)
      _ = try await request(
        "initialize", ["clientInfo": ["name": "omi_coach", "title": "Omi Coach", "version": "1"]])
      try send(["method": "initialized"])
    }
    return try await account()
  }

  func stop() {
    process?.terminate()
    teardown(error: CoachCodexError.notRunning)
  }

  private func launch(codex: URL) throws {
    let process = Process()
    process.executableURL = Self.helperURL
    process.arguments = [codex.path]
    process.environment = [:]
    let stdin = Pipe()
    let stdout = Pipe()
    process.standardInput = stdin
    process.standardOutput = stdout
    process.standardError = FileHandle.nullDevice
    stdout.fileHandleForReading.readabilityHandler = { [weak self] handle in
      let data = handle.availableData
      Task { await self?.receive(data) }
    }
    process.terminationHandler = { [weak self] _ in
      Task { await self?.teardown(error: CoachCodexError.notRunning) }
    }
    try process.run()
    self.process = process
    self.input = stdin.fileHandleForWriting
  }

  private func teardown(error: Error) {
    process = nil
    input = nil
    buffer = Data()
    let waiting = pending.values
    pending = [:]
    for continuation in waiting { continuation.resume(throwing: error) }
    let logins = loginWaiters.values
    loginWaiters = [:]
    for continuation in logins { continuation.resume(throwing: error) }
    let turns = turnWaiters.values
    turnWaiters = [:]
    for continuation in turns { continuation.resume(throwing: error) }
  }

  // MARK: - Account

  func account() async throws -> Account? {
    let data = try await request("account/read", [:])
    let object = try Self.object(data)
    guard let account = object["account"] as? [String: Any] else { return nil }
    return Account(email: account["email"] as? String)
  }

  /// Returns the browser URL. The caller opens it; `waitForLogin` resolves on callback.
  func startLogin() async throws -> (url: URL, loginId: String) {
    let object = try Self.object(try await request("account/login/start", ["type": "chatgpt"]))
    guard let urlString = object["authUrl"] as? String, let url = URL(string: urlString),
      let loginId = object["loginId"] as? String
    else { throw CoachCodexError.server("unexpected login response") }
    return (url, loginId)
  }

  func waitForLogin(_ loginId: String) async throws {
    try await withCheckedThrowingContinuation { continuation in
      loginWaiters[loginId] = continuation
    }
  }

  func cancelLogin(_ loginId: String) async {
    _ = try? await request("account/login/cancel", ["loginId": loginId])
    loginWaiters.removeValue(forKey: loginId)?.resume(throwing: CancellationError())
  }

  func logout() async throws {
    _ = try await request("account/logout", nil)
  }

  // MARK: - Turns

  /// One ephemeral, read-only thread per share. Streams deltas, returns the final text.
  func ask(_ text: String, onDelta: @escaping @Sendable (String) -> Void) async throws -> String {
    let thread = try Self.object(
      try await request(
        "thread/start",
        [
          "ephemeral": true,
          "approvalPolicy": "untrusted",
          "sandbox": "read-only",
          "developerInstructions":
            "Answer using only the text the user shared. Do not run commands, edit files, or browse.",
        ]))
    guard let threadId = (thread["thread"] as? [String: Any])?["id"] as? String else {
      throw CoachCodexError.server("missing thread id")
    }
    self.onDelta = onDelta
    defer { self.onDelta = nil }
    let turn = try Self.object(
      try await request(
        "turn/start", ["threadId": threadId, "input": [["type": "text", "text": text]]]))
    guard let turnId = (turn["turn"] as? [String: Any])?["id"] as? String else {
      throw CoachCodexError.server("missing turn id")
    }
    currentTurn = (threadId, turnId)
    defer { currentTurn = nil }
    return try await withCheckedThrowingContinuation { continuation in
      turnWaiters[turnId] = continuation
    }
  }

  private var currentTurn: (threadId: String, turnId: String)?

  func interrupt() async {
    guard let currentTurn else { return }
    _ = try? await request("turn/interrupt", ["threadId": currentTurn.threadId, "turnId": currentTurn.turnId])
  }

  // MARK: - Wire

  private func request(_ method: String, _ params: [String: Any]?) async throws -> Data {
    let id = nextId
    nextId += 1
    var message: [String: Any] = ["id": id, "method": method]
    if let params { message["params"] = params }
    let line = try JSONSerialization.data(withJSONObject: message)
    return try await withCheckedThrowingContinuation { continuation in
      pending[id] = continuation
      do {
        try write(line)
      } catch {
        pending.removeValue(forKey: id)?.resume(throwing: error)
      }
    }
  }

  private func send(_ message: [String: Any]) throws {
    try write(try JSONSerialization.data(withJSONObject: message))
  }

  private func write(_ line: Data) throws {
    guard let input else { throw CoachCodexError.notRunning }
    try input.write(contentsOf: line + Data([0x0A]))
  }

  private func receive(_ data: Data) {
    guard !data.isEmpty else { return }
    buffer.append(data)
    while let newline = buffer.firstIndex(of: 0x0A) {
      let line = buffer[buffer.startIndex..<newline]
      buffer = Data(buffer[(newline + 1)...])
      guard let message = try? JSONSerialization.jsonObject(with: line) as? [String: Any] else { continue }
      handle(message)
    }
  }

  private func handle(_ message: [String: Any]) {
    let method = message["method"] as? String
    let params = message["params"] as? [String: Any] ?? [:]
    if let id = message["id"] as? Int, method == nil {
      guard let continuation = pending.removeValue(forKey: id) else { return }
      if let error = message["error"] as? [String: Any] {
        continuation.resume(throwing: CoachCodexError.server(error["message"] as? String ?? "unknown"))
      } else {
        let result = message["result"] ?? [String: Any]()
        continuation.resume(returning: (try? JSONSerialization.data(withJSONObject: result)) ?? Data("{}".utf8))
      }
      return
    }
    if let method, let id = message["id"] {
      declineServerRequest(id: id, method: method)
      return
    }
    switch method {
    case "account/login/completed":
      guard let loginId = params["loginId"] as? String, let waiter = loginWaiters.removeValue(forKey: loginId)
      else { return }
      if params["success"] as? Bool == true {
        waiter.resume()
      } else {
        waiter.resume(throwing: CoachCodexError.loginFailed(params["error"] as? String ?? "cancelled"))
      }
    case "item/agentMessage/delta":
      guard let turnId = params["turnId"] as? String, let delta = params["delta"] as? String else { return }
      turnText[turnId, default: ""] += delta
      onDelta?(turnText[turnId] ?? "")
    case "turn/completed":
      guard let turn = params["turn"] as? [String: Any], let turnId = turn["id"] as? String,
        let waiter = turnWaiters.removeValue(forKey: turnId)
      else { return }
      let text = turnText.removeValue(forKey: turnId) ?? ""
      if let error = turn["error"] as? [String: Any] {
        waiter.resume(throwing: CoachCodexError.turnFailed(error["message"] as? String ?? "failed"))
      } else if turn["status"] as? String == "interrupted" {
        waiter.resume(throwing: CancellationError())
      } else {
        waiter.resume(returning: text)
      }
    default:
      return
    }
  }

  /// Codex never gets to run a command, change a file, or ask for more access.
  private func declineServerRequest(id: Any, method: String) {
    let response: [String: Any]
    switch method {
    case "item/commandExecution/requestApproval", "item/fileChange/requestApproval":
      response = ["id": id, "result": ["decision": "decline"]]
    default:
      response = ["id": id, "error": ["code": -32601, "message": "not supported by Omi Coach"]]
    }
    try? send(response)
  }

  private static func object(_ data: Data) throws -> [String: Any] {
    guard let object = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
      throw CoachCodexError.server("unexpected response")
    }
    return object
  }
}
