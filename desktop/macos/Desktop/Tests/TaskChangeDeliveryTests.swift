import GRDB
import XCTest

@testable import Omi_Computer

/// The task endpoints the Mac uses, with the server's rules: every write moves `updated_at` on,
/// reopening clears `completed_at`, and a repeated creation key returns the task it made.
private final class FakeTaskServer: @unchecked Sendable {
  private let lock = NSLock()
  private var tasks: [String: [String: Any]] = [:]
  private var keys: [String: String] = [:]
  private var lastStamp = Date.distantPast
  private var _requests: [(method: String, id: String, body: [String: Any])] = []
  private var _offline = false
  private var _refusedStatus: Int?
  private var _refusesTexts = false
  private var _losesAnswers = false
  private var _beforeAnswer: (@Sendable (_ method: String) async -> Void)?

  var offline: Bool {
    get { lock.withLock { _offline } }
    set { lock.withLock { _offline = newValue } }
  }
  /// Writes are refused with this status and change nothing.
  var refusedStatus: Int? {
    get { lock.withLock { _refusedStatus } }
    set { lock.withLock { _refusedStatus = newValue } }
  }
  /// A change that carries a text is refused whole, as a title over the length limit is.
  var refusesTexts: Bool {
    get { lock.withLock { _refusesTexts } }
    set { lock.withLock { _refusesTexts = newValue } }
  }
  /// Writes are applied, but the Mac never hears back.
  var losesAnswers: Bool {
    get { lock.withLock { _losesAnswers } }
    set { lock.withLock { _losesAnswers = newValue } }
  }
  var beforeAnswer: (@Sendable (_ method: String) async -> Void)? {
    get { lock.withLock { _beforeAnswer } }
    set { lock.withLock { _beforeAnswer = newValue } }
  }

  func writes(to id: String) -> [[String: Any]] {
    lock.withLock { _requests.filter { $0.method == "PATCH" && $0.id == id }.map(\.body) }
  }
  var createdTitles: [String] {
    lock.withLock {
      _requests.filter { $0.method == "POST" && $0.id.isEmpty }.compactMap { $0.body["description"] as? String }
    }
  }
  func field<T>(_ name: String, of id: String) -> T? { lock.withLock { tasks[id]?[name] as? T } }
  func ids(where matches: ([String: Any]) -> Bool) -> [String] {
    lock.withLock { tasks.filter { matches($0.value) }.map(\.key) }
  }
  var openRepeats: [String] {
    ids { $0["source"] as? String == "recurring" && $0["completed"] as? Bool == false }
  }

  /// A task that exists since an hour ago.
  func add(_ id: String, _ fields: [String: Any] = [:]) {
    let hourAgo = Self.text(Date(timeIntervalSinceNow: -3600))
    let start: [String: Any] = [
      "id": id, "description": id, "completed": false, "created_at": hourAgo, "updated_at": hourAgo,
    ]
    lock.withLock { tasks[id] = start.merging(fields) { $1 } }
  }

  /// A change made on another device.
  func phone(_ id: String, _ changes: [String: Any], at date: Date = Date()) {
    lock.withLock { apply(changes, to: id, at: date) }
  }

  func delete(_ id: String) { lock.withLock { tasks[id] = nil } }

  func answer(method: String, id: String?, key: String?, body: [String: Any]) -> (status: Int, body: Data)? {
    lock.withLock {
      if _offline { return nil }
      _requests.append((method, id ?? "", body))
      if method != "GET", let status = _refusedStatus { return (status, Data(#"{"detail":"no"}"#.utf8)) }
      if _refusesTexts, method == "PATCH", body["description"] != nil { return (422, Data(#"{"detail":"no"}"#.utf8)) }
      var target = id
      switch (method, id) {
      case ("GET", _?): break
      case ("PATCH", let id?): apply(body, to: id, at: Date())
      case ("DELETE", let id?):
        tasks[id] = nil
        return (204, Data())
      case ("POST", "batch-delete"?):
        let ids = body["ids"] as? [String] ?? []
        for id in ids { tasks[id] = nil }
        let answer: [String: Any] = ["status": "ok", "deleted_count": ids.count, "deleted_ids": ids]
        return (200, (try? JSONSerialization.data(withJSONObject: answer)) ?? Data())
      case ("POST", nil):
        if let key, let known = keys[key], tasks[known] != nil {
          target = known
        } else {
          let id = "server-\(tasks.count + 1)-\(UUID().uuidString.prefix(4))"
          tasks[id] = ["id": id, "completed": false, "created_at": Self.text(Date())]
          apply(body, to: id, at: Date())
          if let key { keys[key] = id }
          target = id
        }
      default: return (404, Data(#"{"detail":"unknown"}"#.utf8))
      }
      if method != "GET", _losesAnswers { return nil }
      guard let target, let task = tasks[target], let data = try? JSONSerialization.data(withJSONObject: task) else {
        return (404, Data(#"{"detail":"unknown"}"#.utf8))
      }
      return (200, data)
    }
  }

  private func apply(_ changes: [String: Any], to id: String, at date: Date) {
    guard var task = tasks[id] else { return }
    lastStamp = max(date, lastStamp.addingTimeInterval(0.001))
    let stamp = Self.text(lastStamp)
    for (name, value) in changes where name != "clear_due_at" { task[name] = value }
    if changes["clear_due_at"] as? Bool == true { task["due_at"] = nil }
    if let completed = changes["completed"] as? Bool { task["completed_at"] = completed ? stamp : nil }
    task["updated_at"] = stamp
    tasks[id] = task
  }

  static func text(_ date: Date) -> String {
    // Microseconds, as the server writes them.
    let seconds = floor(date.timeIntervalSince1970)
    let whole = ISO8601DateFormatter().string(from: Date(timeIntervalSince1970: seconds)).dropLast()
    return whole + String(format: ".%06dZ", Int((date.timeIntervalSince1970 - seconds) * 1_000_000))
  }
}

private final class FakeTaskServerProtocol: URLProtocol {
  private static let lock = NSLock()
  private nonisolated(unsafe) static var _server: FakeTaskServer?
  static var server: FakeTaskServer? {
    get { lock.withLock { _server } }
    set { lock.withLock { _server = newValue } }
  }

  override class func canInit(with request: URLRequest) -> Bool { true }
  override class func canonicalRequest(for request: URLRequest) -> URLRequest { request }
  override func stopLoading() {}

  override func startLoading() {
    guard let url = request.url, let server = Self.server else { return }
    let method = request.httpMethod ?? "GET"
    let parts = url.path.split(separator: "/").map(String.init)
    let isTask = parts.count >= 2 && parts[0] == "v1" && parts[1] == "action-items"
    let body = Self.body(of: request).flatMap { try? JSONSerialization.jsonObject(with: $0) as? [String: Any] } ?? [:]
    let reply =
      isTask
      ? server.answer(
        method: method, id: parts.count > 2 ? parts[2] : nil,
        key: request.value(forHTTPHeaderField: "Idempotency-Key"), body: body)
      : (404, Data(#"{"detail":"unknown"}"#.utf8))
    let gate = server.beforeAnswer
    nonisolated(unsafe) let loader = self
    Task { @Sendable in
      await gate?(method)
      guard let reply,
        let response = HTTPURLResponse(url: url, statusCode: reply.0, httpVersion: nil, headerFields: nil)
      else {
        loader.client?.urlProtocol(loader, didFailWithError: URLError(.notConnectedToInternet))
        return
      }
      loader.client?.urlProtocol(loader, didReceive: response, cacheStoragePolicy: .notAllowed)
      loader.client?.urlProtocol(loader, didLoad: reply.1)
      loader.client?.urlProtocolDidFinishLoading(loader)
    }
  }

  private static func body(of request: URLRequest) -> Data? {
    if let body = request.httpBody { return body }
    guard let stream = request.httpBodyStream else { return nil }
    stream.open()
    defer { stream.close() }
    var data = Data()
    var buffer = [UInt8](repeating: 0, count: 4096)
    while case let count = stream.read(&buffer, maxLength: buffer.count), count > 0 {
      data.append(buffer, count: count)
    }
    return data
  }
}

extension APIClient {
  fileprivate func setTaskServerAuthorization() { testAuthHeader = "Bearer task-change-test" }
}

/// What the user did to a task arrives once and whole, whatever happens on the way.
@MainActor
final class TaskChangeDeliveryTests: XCTestCase {
  private let ownerID = "task-delivery-\(UUID().uuidString)"
  private let due = Date(timeIntervalSince1970: 1_700_000_000)
  private let server = FakeTaskServer()
  private let owner = TaskSyncOwnerTestFixture()
  private var store: TasksStore { TasksStore.shared }
  private var storage: ActionItemStorage { ActionItemStorage.shared }

  override func setUp() async throws {
    setenv("OMI_PYTHON_API_URL", "https://task-change-delivery.test/", 1)
    try await owner.establish(ownerID: ownerID)
    try await RewindDatabase.shared.switchUser(to: ownerID)
    await storage.invalidateCache()
    store.resetSessionState()
    FakeTaskServerProtocol.server = server
    let configuration = URLSessionConfiguration.ephemeral
    configuration.protocolClasses = [FakeTaskServerProtocol.self]
    let client = APIClient(session: URLSession(configuration: configuration))
    await client.setTaskServerAuthorization()
    store.api = client
    store.uploads = UnsyncedTaskSyncOperations(
      allowsUpload: { true }, createRemote: { try await $0.create(using: client, authorizationSnapshot: $1) })
  }

  override func tearDown() async throws {
    store.api = .shared
    store.uploads = UnsyncedTaskSyncOperations()
    store.resetSessionState()
    FakeTaskServerProtocol.server = nil
    unsetenv("OMI_PYTHON_API_URL")
    await storage.invalidateCache()
    await RewindDatabase.shared.close()
    RewindDatabase.currentUserId = nil
    if let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask).first {
      try? FileManager.default.removeItem(at: support.appendingPathComponent("Omi/users/\(ownerID)"))
    }
    try await owner.restore()
  }

  // MARK: - One finish, one next task

  func testAQuitBetweenTheAnswerAndTheNextRepeatKeepsTheSeries() async throws {
    let task = try await known("plants", repeating: true)
    // The process dies when the next occurrence is about to be stored.
    try await sql(
      "CREATE TRIGGER quit BEFORE INSERT ON action_items WHEN NEW.source = 'recurring' "
        + "BEGIN SELECT RAISE(ABORT, 'quit'); END")
    _ = await store.toggleTask(task)
    XCTAssertEqual(server.field("completed", of: "plants"), true)
    try await sql("DROP TRIGGER quit")

    await relaunch()

    XCTAssertEqual(server.openRepeats.count, 1)
    let open = try await openTasks()
    XCTAssertEqual(open.map(\.recurrenceParentId), ["plants"])
    XCTAssertEqual(server.writes(to: "plants").count, 1, "the finish was taken; it is not sent again")
  }

  func testAFinishWhoseAnswerWasLostMakesOneNextTask() async throws {
    let task = try await known("plants", repeating: true)
    server.losesAnswers = true
    _ = await store.toggleTask(task)
    server.losesAnswers = false

    await relaunch()
    await relaunch()

    XCTAssertEqual(server.openRepeats.count, 1)
    XCTAssertEqual(server.field("completed", of: "plants"), true)
  }

  func testFinishingWhileTheCreateIsOnItsWayMakesOneNextTask() async throws {
    let (arrived, signalArrived) = AsyncStream<Void>.makeStream()
    let (allowed, allow) = AsyncStream<Void>.makeStream()
    server.beforeAnswer = { method in
      guard method == "POST" else { return }
      signalArrived.yield(())
      for await _ in allowed { break }
    }
    let created = await store.createTask(
      description: "Stretch", dueAt: due, priority: nil, recurrenceRule: "daily")
    let task = try XCTUnwrap(created)
    for await _ in arrived { break }
    server.beforeAnswer = nil

    let finished = await store.toggleTask(task)
    XCTAssertTrue(finished)
    allow.yield(())
    try await waitUntil { self.server.openRepeats.count > 0 }
    await relaunch()

    XCTAssertEqual(server.openRepeats.count, 1)
    XCTAssertEqual(server.ids { $0["completed"] as? Bool == true }.count, 1)
    let open = try await openTasks()
    XCTAssertEqual(open.map(\.description), ["Stretch"])
  }

  func testATaskMadeAndFinishedOfflineRepeatsOnceAfterReconnecting() async throws {
    server.offline = true
    let created = await store.createTask(
      description: "Stretch", dueAt: due, priority: nil, recurrenceRule: "daily")
    _ = await store.toggleTask(try XCTUnwrap(created))
    server.offline = false

    await relaunch()
    await relaunch()

    XCTAssertEqual(server.openRepeats.count, 1)
    XCTAssertEqual(server.ids { $0["completed"] as? Bool == true }.count, 1)
  }

  func testFinishingTheSameOccurrenceAgainDoesNotAddAnother() async throws {
    let task = try await known("plants", repeating: true)
    _ = await store.toggleTask(task)
    let done = try await row("plants")
    _ = await store.toggleTask(done.toTaskActionItem())
    let open = try await row("plants")
    XCTAssertFalse(open.completed)
    _ = await store.toggleTask(open.toTaskActionItem())

    XCTAssertEqual(server.openRepeats.count, 1)
  }

  func testAFinishFromAReminderOrSiriAlsoLeavesTheNextTask() async throws {
    _ = try await known("plants", repeating: true)
    let snapshot = try XCTUnwrap(RuntimeOwnerIdentity.captureAuthorizationSnapshot())
    try await store.finishTask(id: "plants", authorizationSnapshot: snapshot) {
      self.server.phone("plants", ["completed": true])
    }
    XCTAssertEqual(server.openRepeats.count, 1)

    _ = try await known("water", repeating: true)
    server.offline = true
    try? await store.finishTask(id: "water", keepsUnsent: true, authorizationSnapshot: snapshot) {
      throw URLError(.notConnectedToInternet)
    }
    server.offline = false
    await relaunch()
    XCTAssertEqual(server.openRepeats.count, 2)

    _ = try await known("failed", repeating: true)
    try? await store.finishTask(id: "failed", authorizationSnapshot: snapshot) { throw URLError(.timedOut) }
    let failed = try await row("failed")
    XCTAssertFalse(failed.completed, "Siri said it did not work, so it must not happen later")
    XCTAssertTrue(failed.pendingEdits.isEmpty)
  }

  func testDeletingAFinishThatWasNotSentKeepsTheSeries() async throws {
    let task = try await known("plants", repeating: true)
    server.offline = true
    _ = await store.toggleTask(task)
    let done = try await row("plants").toTaskActionItem()
    await store.deleteTask(done)
    server.offline = false

    await relaunch()

    XCTAssertEqual(server.openRepeats.count, 1)
    XCTAssertEqual(server.ids { _ in true }.count, 1, "the finished task itself is gone")
  }

  func testTwoMacsMakeOneNextTaskWhenOneMovedTheDate() async throws {
    let task = try await known("plants", repeating: true)
    server.offline = true
    await store.updateTask(task, dueAt: due.addingTimeInterval(86_400))
    let moved = try await row("plants").toTaskActionItem()
    _ = await store.toggleTask(moved)
    server.offline = false
    // The other Mac finished the task on its old date and made the next one.
    var other = ActionItemRecord.from(task)
    other.completed = true
    let next = try XCTUnwrap(other.nextOccurrence())
    server.phone("plants", ["completed": true])
    _ = server.answer(
      method: "POST", id: nil, key: next.creationKey,
      body: ["description": "plants", "source": "recurring", "recurrence_rule": "daily"])

    await relaunch()

    XCTAssertEqual(server.openRepeats.count, 1)
  }

  func testAWaitingRepeatDeletedWhileAnotherIsSentIsNotCreated() async throws {
    // Left by a quit in an earlier session.
    var earlier = ActionItemRecord(description: "earlier", source: "recurring", dueAt: due, recurrenceRule: "daily")
    earlier.createdAt = Date(timeIntervalSinceNow: -60)
    earlier.repeatKey = "mac-repeat-earlier"
    _ = try await storage.insertLocalActionItem(earlier, authorization: .unrestricted)
    let task = try await known("plants", repeating: true)
    let (arrived, signalArrived) = AsyncStream<Void>.makeStream()
    let (allowed, allow) = AsyncStream<Void>.makeStream()
    server.beforeAnswer = { method in
      guard method == "POST" else { return }
      signalArrived.yield(())
      for await _ in allowed { break }
    }
    let store = store
    let finish = Task { await store.toggleTask(task) }
    for await _ in arrived { break }
    server.beforeAnswer = nil
    let open = try await openTasks()
    let waiting = try XCTUnwrap(open.first { $0.description == "plants" })
    await store.deleteTask(waiting)
    allow.yield(())
    _ = await finish.value

    XCTAssertEqual(server.createdTitles, ["earlier"])
  }

  // MARK: - A saved answer settles only what it carried

  func testATextTheServerRefusesDoesNotTakeTheFinishWithIt() async throws {
    let task = try await known("plants", repeating: true)
    server.offline = true
    await store.updateTask(task, description: String(repeating: "x", count: 5000))
    let edited = try await row("plants").toTaskActionItem()
    _ = await store.toggleTask(edited)
    server.offline = false
    server.refusesTexts = true
    OmiToastCenter.shared.confirm("nothing yet")

    await relaunch()

    XCTAssertEqual(server.field("completed", of: "plants"), true)
    XCTAssertEqual(OmiToastCenter.shared.current?.message, "Couldn't save the task change. Try again.")
    let stored = try await row("plants")
    XCTAssertTrue(stored.completed)
    XCTAssertEqual(stored.description, "plants")
    XCTAssertTrue(stored.pendingEdits.isEmpty)
    XCTAssertEqual(server.openRepeats.count, 1)
  }

  func testATitleChangedOfflineSurvivesALaterFinish() async throws {
    let task = try await known("note")
    server.offline = true
    await store.updateTask(task, description: "new title")
    server.offline = false

    let edited = try await row("note").toTaskActionItem()
    let finished = await store.toggleTask(edited)

    XCTAssertTrue(finished)
    await relaunch()
    XCTAssertEqual(server.field("description", of: "note"), "new title")
    XCTAssertEqual(server.field("completed", of: "note"), true)
    let stored = try await row("note")
    XCTAssertEqual(stored.description, "new title")
    XCTAssertTrue(stored.pendingEdits.isEmpty)
  }

  func testAFinishMadeOfflineSurvivesALaterTitleChange() async throws {
    let task = try await known("note", repeating: true)
    server.offline = true
    _ = await store.toggleTask(task)
    server.offline = false

    let done = try await row("note").toTaskActionItem()
    await store.updateTask(done, description: "new title")
    await relaunch()

    XCTAssertEqual(server.field("description", of: "note"), "new title")
    XCTAssertEqual(server.field("completed", of: "note"), true)
    let stored = try await row("note")
    XCTAssertTrue(stored.completed)
    XCTAssertEqual(server.openRepeats.count, 1)
  }

  func testAValueChangedAgainWhileTheFirstIsOnItsWayIsSentToo() async throws {
    let task = try await known("note")
    let (arrived, signalArrived) = AsyncStream<Void>.makeStream()
    let (allowed, allow) = AsyncStream<Void>.makeStream()
    server.beforeAnswer = { method in
      guard method == "PATCH" else { return }
      signalArrived.yield(())
      for await _ in allowed { break }
    }
    let store = store
    let first = Task { await store.updateTask(task, description: "first") }
    for await _ in arrived { break }
    server.beforeAnswer = nil
    let second = Task { await store.updateTask(task, description: "second") }
    try await waitUntil { try await self.row("note").description == "second" }
    allow.yield(())
    _ = await first.value
    _ = await second.value

    XCTAssertEqual(server.field("description", of: "note"), "second")
    let stored = try await row("note")
    XCTAssertEqual(stored.description, "second")
    XCTAssertTrue(stored.pendingEdits.isEmpty)
  }

  // MARK: - Newer changes elsewhere

  func testATaskReopenedLaterOnThePhoneStaysOpen() async throws {
    let task = try await known("plants", repeating: true)
    server.offline = true
    _ = await store.toggleTask(task)
    server.offline = false
    server.phone("plants", ["completed": true], at: Date(timeIntervalSinceNow: 60))
    server.phone("plants", ["completed": false], at: Date(timeIntervalSinceNow: 120))

    await relaunch()

    XCTAssertEqual(server.field("completed", of: "plants"), false)
    XCTAssertTrue(server.writes(to: "plants").isEmpty)
    let stored = try await row("plants")
    XCTAssertFalse(stored.completed)
    XCTAssertTrue(stored.pendingEdits.isEmpty)
    XCTAssertEqual(server.openRepeats, [], "a finish that did not stand makes no next task")
  }

  func testATaskFinishedLaterOnThePhoneStaysFinished() async throws {
    server.add("note", ["completed": true, "completed_at": FakeTaskServer.text(Date(timeIntervalSinceNow: -1800))])
    let task = try await known("note", add: false)
    server.offline = true
    _ = await store.toggleTask(task)
    server.offline = false
    server.phone("note", ["completed": false], at: Date(timeIntervalSinceNow: 60))
    server.phone("note", ["completed": true], at: Date(timeIntervalSinceNow: 120))

    await relaunch()

    XCTAssertEqual(server.field("completed", of: "note"), true)
    let stored = try await row("note")
    XCTAssertTrue(stored.completed)
  }

  func testAnotherFieldChangedLaterOnThePhoneKeepsBothChanges() async throws {
    let task = try await known("note", repeating: true)
    server.offline = true
    _ = await store.toggleTask(task)
    server.offline = false
    server.phone("note", ["description": "phone title"], at: Date(timeIntervalSinceNow: 60))

    await relaunch()

    XCTAssertEqual(server.field("completed", of: "note"), true)
    XCTAssertEqual(server.field("description", of: "note"), "phone title")
    let stored = try await row("note")
    XCTAssertTrue(stored.completed)
    XCTAssertEqual(stored.description, "phone title")
    XCTAssertEqual(server.openRepeats.count, 1)
  }

  func testTheMacsOwnSavedEditIsNotTakenForSomebodyReopeningTheTask() async throws {
    let task = try await known("note")
    server.offline = true
    _ = await store.toggleTask(task)
    server.offline = false
    // The tag write goes out on its own and moves the server's clock on.
    let done = try await row("note").toTaskActionItem()
    await store.updateTaskTags(done, tags: ["home"])

    await relaunch()

    XCTAssertEqual(server.field("completed", of: "note"), true)
    let stored = try await row("note")
    XCTAssertTrue(stored.completed)
  }

  // MARK: - Nothing disappears silently

  func testAReopenedTaskIsNotRemovedBecauseTheServerStillListsItAsDone() async throws {
    server.add("note", ["completed": true, "completed_at": FakeTaskServer.text(Date(timeIntervalSinceNow: -1800))])
    let task = try await known("note", add: false)
    server.offline = true
    _ = await store.toggleTask(task)
    server.offline = false

    _ = try await storage.hardDeleteAbsentTasks(apiIds: ["another"], authorization: .unrestricted)
    await relaunch()

    XCTAssertEqual(server.field("completed", of: "note"), false)
  }

  func testAChangeTheLocalStoreCannotKeepIsAnnounced() async throws {
    let message = "Couldn't save the task change. Try again."
    let task = try await known("note")
    try await sql("CREATE TRIGGER locked BEFORE UPDATE ON action_items BEGIN SELECT RAISE(ABORT, 'locked'); END")
    try await sql("CREATE TRIGGER locked_insert BEFORE INSERT ON action_items BEGIN SELECT RAISE(ABORT, 'locked'); END")
    server.offline = true

    let changes: [(String, () async -> Void)] = [
      ("finish", { _ = await self.store.toggleTask(task) }),
      ("edit", { _ = await self.store.updateTask(task, description: "lost") }),
      ("delete", { await self.store.deleteTask(task) }),
      ("tags", { await self.store.updateTaskTags(task, tags: ["home"]) }),
      ("create", { _ = await self.store.createTask(description: "lost", dueAt: nil, priority: nil) }),
    ]
    for (name, change) in changes {
      OmiToastCenter.shared.confirm("nothing yet")
      await change()
      XCTAssertEqual(OmiToastCenter.shared.current?.message, message, name)
    }
  }

  func testARefusedFinishIsUndoneAndAnnounced() async throws {
    let task = try await known("plants", repeating: true)
    server.refusedStatus = 422
    OmiToastCenter.shared.confirm("nothing yet")

    let finished = await store.toggleTask(task)

    XCTAssertFalse(finished)
    XCTAssertEqual(OmiToastCenter.shared.current?.message, "Couldn't save the task change. Try again.")
    let stored = try await row("plants")
    XCTAssertFalse(stored.completed)
    XCTAssertTrue(stored.pendingEdits.isEmpty)
    let open = try await openTasks()
    XCTAssertEqual(open.map(\.id), ["plants"])
  }

  func testUndoOfADeleteKeepsTheTaskOnItsConversation() async throws {
    server.add("call", ["conversation_id": "conversation-1"])
    let task = try await known("call", add: false)
    await store.deleteTask(task)
    XCTAssertNil(server.field("id", of: "call") as String?)

    let restored = await store.restoreTask(task)

    let id = try XCTUnwrap(restored?.id)
    XCTAssertEqual(server.field("conversation_id", of: id), "conversation-1")
    XCTAssertEqual(restored?.conversationId, "conversation-1")
    let stored = try await row(id)
    XCTAssertEqual(stored.conversationId, "conversation-1")
  }

  // MARK: - Helpers

  /// A task both the server and this Mac have.
  private func known(_ id: String, repeating: Bool = false, add: Bool = true) async throws -> TaskActionItem {
    if add {
      server.add(id, repeating ? ["recurrence_rule": "daily", "due_at": FakeTaskServer.text(due)] : [:])
    }
    let snapshot = try XCTUnwrap(RuntimeOwnerIdentity.captureAuthorizationSnapshot())
    let task = try await store.api.getActionItem(id: id, expectedOwnerId: ownerID, authorizationSnapshot: snapshot)
    try await storage.syncTaskActionItems([task], authorization: .unrestricted)
    return try await row(id).toTaskActionItem()
  }

  private func row(_ id: String) async throws -> ActionItemRecord {
    let row = try await storage.getActionItemByBackendId(id)
    return try XCTUnwrap(row)
  }

  private func openTasks() async throws -> [TaskActionItem] {
    try await storage.getLocalActionItems(limit: 50, offset: 0, completed: false)
  }

  /// Omi starts again and is online.
  private func relaunch() async {
    store.resetSessionState()
    await store.retryUnsyncedItems(includeRecent: true)
  }

  private func sql(_ statement: String) async throws {
    let pool = await RewindDatabase.shared.getDatabaseQueue()
    try await XCTUnwrap(pool).write { try $0.execute(sql: statement) }
  }

  private func waitUntil(_ condition: () async throws -> Bool) async throws {
    for _ in 0..<500 {
      if try await condition() { return }
      // omi-test-quality: wall-clock-wait -- the create it waits for runs in a detached task of the store
      try await Task.sleep(for: .milliseconds(10))
    }
    XCTFail("timed out")
  }
}
