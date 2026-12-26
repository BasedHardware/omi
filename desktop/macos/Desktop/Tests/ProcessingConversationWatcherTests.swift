import XCTest

@testable import Omi_Computer

/// The watcher follows a processing row to a terminal state with injected
/// clock and sleeper, publishes the resolved row, and emits telemetry.
@MainActor
final class ProcessingConversationWatcherTests: XCTestCase {
  nonisolated private static let base = Date(timeIntervalSince1970: 1_700_000_000)

  nonisolated private static func conversation(
    id: String = "c1",
    status: ConversationStatus,
    deferred: Bool = false,
    isFromCache: Bool = false,
    title: String = "",
    homeStep: String? = nil,
    wait: String? = nil
  ) -> ServerConversation {
    ServerConversation(
      id: id,
      createdAt: base,
      updatedAt: nil,
      startedAt: nil,
      finishedAt: base,
      isFromCache: isFromCache,
      structured: Structured(title: title, overview: "", emoji: "", category: "", actionItems: [], events: []),
      transcriptSegments: [],
      transcriptSegmentsIncluded: false,
      geolocation: nil,
      photos: [],
      appsResults: [],
      source: .desktop,
      language: nil,
      status: status,
      homeStep: homeStep,
      transcriptionWaitState: wait,
      discarded: false,
      deleted: false,
      isLocked: false,
      starred: false,
      folderId: nil,
      inputDeviceName: nil,
      deferred: deferred
    )
  }

  /// Serialises the watcher's sleeps so a test can step it deterministically.
  private actor StepClock {
    private var waiters: [CheckedContinuation<Void, Error>] = []
    private(set) var requestedDelays: [UInt64] = []

    func sleep(_ nanoseconds: UInt64) async throws {
      try await withCheckedThrowingContinuation { continuation in
        requestedDelays.append(nanoseconds)
        waiters.append(continuation)
      }
    }

    /// Release one pending sleep. Yields until a sleeper is actually waiting.
    func step() async {
      while waiters.isEmpty {
        await Task.yield()
      }
      waiters.removeFirst().resume()
    }
  }

  /// Scripted detail responses; the last entry repeats.
  private actor FetchScript {
    private var responses: [Result<ServerConversation, Error>]
    private(set) var calls = 0

    init(_ responses: [Result<ServerConversation, Error>]) {
      self.responses = responses
    }

    func next() throws -> ServerConversation {
      calls += 1
      let result = responses.count > 1 ? responses.removeFirst() : responses[0]
      return try result.get()
    }
  }

  private struct Boom: Error {}

  private func settle() async {
    for _ in 0..<40 { await Task.yield() }
  }

  func test_pollDelays_backOffThenRepeatLast() {
    XCTAssertEqual(ProcessingConversationWatcher.pollDelay(attempt: 0), 3)
    XCTAssertEqual(ProcessingConversationWatcher.pollDelay(attempt: 5), 60)
    XCTAssertEqual(ProcessingConversationWatcher.pollDelay(attempt: 50), 60)
  }

  func test_detailOpenClaimsOnceAndPollsUntilTheServerRearmsDeferred() async {
    var responses = [
      Self.conversation(status: .processing),
      Self.conversation(status: .completed, deferred: true),
    ]
    var pollRequests: [Bool] = []
    var processingStates: [Bool] = []

    await ProcessingConversationWatcher.followDetail(
      fetch: { polling in
        pollRequests.append(polling)
        return responses.isEmpty ? nil : responses.removeFirst()
      },
      onResponse: { _, isProcessing in processingStates.append(isProcessing) },
      sleeper: { _ in }
    )

    XCTAssertEqual(pollRequests, [false, true])
    XCTAssertEqual(processingStates, [true, false])

    await ProcessingConversationWatcher.followDetail(
      fetch: { polling in
        pollRequests.append(polling)
        return polling ? nil : Self.conversation(status: .completed, title: "Summary")
      },
      onResponse: { row, isProcessing in
        XCTAssertEqual(row.structured.title, "Summary")
        XCTAssertFalse(isProcessing)
      },
      sleeper: { _ in XCTFail("A completed response must not schedule a poll") }
    )
    XCTAssertEqual(pollRequests, [false, true, false])
  }

  func test_completedWritingDetailPollsForNotes() async {
    var writing = Self.conversation(status: .completed)
    writing.tileState = "writing"
    var requests: [Bool] = []
    await ProcessingConversationWatcher.followDetail(
      fetch: { polling in
        requests.append(polling)
        return polling ? Self.conversation(status: .completed, title: "Notes") : writing
      },
      onResponse: { row, pending in
        if !pending { XCTAssertEqual(row.structured.title, "Notes") }
      },
      sleeper: { _ in }
    )
    XCTAssertEqual(requests, [false, true])
  }

  func test_failedHomeProjectionIsNotWatched() {
    for status in [ConversationStatus.processing, .merging, .inProgress] {
      var failed = Self.conversation(status: status)
      failed.homeStep = "failed"
      XCTAssertFalse(ProcessingConversationWatcher.shouldWatch(failed))
    }
  }

  func test_transcribingRowIsFollowedButNeverReportedStuck() async {
    let transcribing = Self.conversation(status: .processing, homeStep: "transcribing")
    XCTAssertTrue(ProcessingConversationWatcher.shouldWatch(transcribing))
    XCTAssertFalse(
      ProcessingConversationWatcher.shouldWatch(Self.conversation(status: .completed, wait: "overdue")))
    let clock = StepClock()
    let script = FetchScript([.success(transcribing)])
    var stalled = 0
    let watcher = ProcessingConversationWatcher(
      fetch: { _ in try await script.next() }, sleeper: { try await clock.sleep($0) },
      now: { Self.base.addingTimeInterval(7200) },
      onResolved: { _ in }, onCompleted: { _, _, _ in }, onStalled: { _, _ in stalled += 1 })
    watcher.sync(with: [transcribing])
    await clock.step()
    await clock.step()
    watcher.stopAll()
    XCTAssertEqual(stalled, 0)
  }

  func test_unknownStatusIsAskedAboutOnceThroughTheBackoffAndNeverReportedStuck() async {
    let unknown = Self.conversation(status: .unknown)
    let clock = StepClock()
    var fetches = 0
    var stalled = 0
    let watcher = ProcessingConversationWatcher(
      fetch: { _ in
        await MainActor.run { fetches += 1 }
        return unknown
      },
      sleeper: { try await clock.sleep($0) }, now: { Self.base.addingTimeInterval(7200) },
      onResolved: { _ in }, onCompleted: { _, _, _ in }, onStalled: { _, _ in stalled += 1 })
    watcher.sync(with: [unknown])
    let limit = ProcessingConversationWatcher.pollDelaysSeconds.count
    for _ in 0..<limit {
      await clock.step()
      await settle()
    }
    XCTAssertEqual(fetches, limit)
    XCTAssertTrue(watcher.watchedIDs.isEmpty)
    watcher.sync(with: [unknown])
    XCTAssertTrue(watcher.watchedIDs.isEmpty, "Another list refresh must not start the asking again")
    XCTAssertEqual(stalled, 0)
    watcher.sync(with: [Self.conversation(status: .processing)])
    XCTAssertEqual(watcher.watchedIDs, ["c1"], "A status this version knows is followed as usual")
    watcher.stopAll()
  }

  func test_shouldWatch_onlyLivePipelineRows() {
    XCTAssertTrue(ProcessingConversationWatcher.shouldWatch(Self.conversation(status: .processing)))
    XCTAssertTrue(ProcessingConversationWatcher.shouldWatch(Self.conversation(status: .inProgress)))
    XCTAssertFalse(ProcessingConversationWatcher.shouldWatch(Self.conversation(status: .completed, title: "T")))
    XCTAssertFalse(ProcessingConversationWatcher.shouldWatch(Self.conversation(status: .failed)))
    XCTAssertFalse(
      ProcessingConversationWatcher.shouldWatch(Self.conversation(status: .processing, deferred: true)),
      "Nothing is running for a deferred row; polling it would only burn requests")
  }

  func test_resolvesProcessingRow_publishesAndEmitsElapsed() async {
    let clock = StepClock()
    let script = FetchScript([
      .success(Self.conversation(status: .processing)),
      .success(Self.conversation(status: .completed, title: "Done")),
    ])
    var now = Self.base.addingTimeInterval(10)
    var resolved: [ServerConversation] = []
    var completedEvents: [(String, Int, String)] = []
    var stalledEvents: [(String, Int)] = []

    let watcher = ProcessingConversationWatcher(
      fetch: { _ in try await script.next() },
      sleeper: { try await clock.sleep($0) },
      now: { now },
      onResolved: { resolved.append($0) },
      onCompleted: { completedEvents.append(($0, $1, $2)) },
      onStalled: { stalledEvents.append(($0, $1)) }
    )

    watcher.sync(with: [Self.conversation(status: .processing)])
    XCTAssertEqual(watcher.watchedIDs, ["c1"])

    await clock.step()  // first poll → still processing
    await settle()
    XCTAssertEqual(resolved.map(\.status), [.processing], "Interim detail is published for the provisional title")
    XCTAssertEqual(completedEvents.count, 0)

    now = Self.base.addingTimeInterval(42)
    await clock.step()  // second poll → completed
    await settle()

    XCTAssertEqual(resolved.last?.structured.title, "Done")
    XCTAssertEqual(completedEvents.count, 1)
    XCTAssertEqual(completedEvents.first?.1, 42)
    XCTAssertEqual(completedEvents.first?.2, "completed")
    XCTAssertTrue(stalledEvents.isEmpty)
    XCTAssertTrue(watcher.watchedIDs.isEmpty)
    XCTAssertTrue(watcher.isSettlingDerived("c1"), "Derived effects are still landing after status flips")
    let delays = await clock.requestedDelays
    XCTAssertEqual(Array(delays.prefix(2)), [3_000_000_000, 5_000_000_000])

    await clock.step()  // grace sleep → refetch → settled
    await settle()
    XCTAssertFalse(watcher.isSettlingDerived("c1"))
    XCTAssertEqual(resolved.count, 3, "Grace refetch republishes the row with its derived fields")
  }

  func test_failedOutcome_doesNotEnterSettling() async {
    let clock = StepClock()
    let script = FetchScript([.success(Self.conversation(status: .failed))])
    var completedEvents: [String] = []
    let watcher = ProcessingConversationWatcher(
      fetch: { _ in try await script.next() },
      sleeper: { try await clock.sleep($0) },
      now: { Self.base.addingTimeInterval(5) },
      onResolved: { _ in },
      onCompleted: { completedEvents.append($2) },
      onStalled: { _, _ in }
    )
    watcher.sync(with: [Self.conversation(status: .processing)])
    await clock.step()
    await settle()
    XCTAssertEqual(completedEvents, ["failed"])
    XCTAssertFalse(watcher.isSettlingDerived("c1"))
  }

  func test_stalledReportedOnce_evenWhileFetchesFail() async {
    let clock = StepClock()
    let script = FetchScript([.failure(Boom())])
    var stalledEvents: [(String, Int)] = []
    var resolvedCount = 0
    var completedCount = 0
    let watcher = ProcessingConversationWatcher(
      fetch: { _ in try await script.next() },
      sleeper: { try await clock.sleep($0) },
      now: { Self.base.addingTimeInterval(ConversationProcessingProgress.stalledAfter + 5) },
      onResolved: { _ in resolvedCount += 1 },
      onCompleted: { _, _, _ in completedCount += 1 },
      onStalled: { stalledEvents.append(($0, $1)) }
    )
    watcher.sync(with: [Self.conversation(status: .processing)])
    await settle()
    XCTAssertEqual(stalledEvents.count, 1, "Stalled is reported from the first observation")
    XCTAssertEqual(stalledEvents.first?.1, Int(ConversationProcessingProgress.stalledAfter + 5))
    await clock.step()
    await settle()
    await clock.step()
    await settle()
    XCTAssertEqual(stalledEvents.count, 1, "Later polls must not re-report")
    XCTAssertEqual(resolvedCount, 0, "Nothing to publish while fetches fail")
    XCTAssertEqual(completedCount, 0)
    XCTAssertEqual(watcher.watchedIDs, ["c1"], "The watcher never gives up while the row is visible")
    watcher.stopAll()
  }

  func test_aRowProcessedAgainIsTimedFromTheRestart() {
    let dayLater = Self.base.addingTimeInterval(86_400)
    var stalled = 0
    let watcher = ProcessingConversationWatcher(
      fetch: { _ in throw Boom() },
      sleeper: { _ in throw CancellationError() },
      now: { dayLater },
      onResolved: { _ in },
      onCompleted: { _, _, _ in },
      onStalled: { _, _ in stalled += 1 }
    )
    defer { watcher.stopAll() }
    let processing = Self.conversation(status: .processing)

    watcher.sync(with: [processing])
    XCTAssertNil(watcher.restartedAt("c1"), "A row first seen while processing keeps its own clock")

    watcher.sync(with: [Self.conversation(status: .completed, title: "Notes")])
    watcher.sync(with: [processing])
    XCTAssertEqual(watcher.restartedAt("c1"), dayLater)
  }

  func test_openingAWaitingRowStartsItsWait_andACachedPaintDoesNot() async {
    let clock = StepClock()
    var time = Self.base.addingTimeInterval(86_400)
    var stalled = 0
    let watcher = ProcessingConversationWatcher(
      fetch: { _ in throw Boom() },
      sleeper: { try await clock.sleep($0) },
      now: { time },
      onResolved: { _ in },
      onCompleted: { _, _, _ in },
      onStalled: { _, _ in stalled += 1 }
    )
    defer { watcher.stopAll() }
    watcher.sync(with: [Self.conversation(status: .processing, deferred: true)])
    watcher.sync(with: [Self.conversation(status: .processing, isFromCache: true)])
    await settle()
    XCTAssertNil(watcher.restartedAt("c1"), "The cache drops the waiting flag; that is not a new run")
    XCTAssertEqual(stalled, 0, "A cached row cannot tell that a run is stuck")

    time = time.addingTimeInterval(3600)
    watcher.sync(with: [Self.conversation(status: .processing)])
    XCTAssertEqual(watcher.restartedAt("c1"), time)
  }

  func test_openingACachedRowBeforeTheFirstListIsNotStuckAtOnce() {
    let opened = Self.base.addingTimeInterval(86_400)
    let watcher = ProcessingConversationWatcher(
      fetch: { _ in throw Boom() },
      now: { opened },
      onResolved: { _ in },
      onCompleted: { _, _, _ in },
      onStalled: { _, _ in }
    )
    watcher.opened(Self.conversation(status: .processing, isFromCache: true))

    // The server started on it when it was opened, and its row carries yesterday's times.
    func phase(after wait: TimeInterval) -> ConversationProcessingPhase {
      ConversationProcessingProgress.phase(
        for: Self.conversation(status: .processing), restartedAt: watcher.restartedAt("c1"),
        now: opened.addingTimeInterval(wait))
    }
    XCTAssertEqual(phase(after: 5), .summarizing)
    XCTAssertEqual(phase(after: 601), .stalled)
  }

  func test_reprocessRestartsTheWait_untilItFails() {
    let watcher = ProcessingConversationWatcher(
      fetch: { _ in throw Boom() },
      now: { Self.base },
      onResolved: { _ in },
      onCompleted: { _, _, _ in },
      onStalled: { _, _ in }
    )
    watcher.reprocessStarted("c1")
    watcher.reprocessFailed("c1", error: URLError(.timedOut))
    XCTAssertEqual(watcher.restartedAt("c1"), Self.base, "The server may still be working")
    watcher.reprocessFailed("c1", error: Boom())
    XCTAssertNil(watcher.restartedAt("c1"))
  }

  func test_syncStopsFollowingRowsThatLeftTheList() async {
    let clock = StepClock()
    let script = FetchScript([.success(Self.conversation(status: .processing))])
    let watcher = ProcessingConversationWatcher(
      fetch: { _ in try await script.next() },
      sleeper: { try await clock.sleep($0) },
      now: { Self.base },
      onResolved: { _ in },
      onCompleted: { _, _, _ in },
      onStalled: { _, _ in }
    )
    watcher.sync(with: [
      Self.conversation(id: "a", status: .processing), Self.conversation(id: "b", status: .processing),
    ])
    XCTAssertEqual(watcher.watchedIDs, ["a", "b"])
    watcher.sync(with: [Self.conversation(id: "b", status: .processing)])
    XCTAssertEqual(watcher.watchedIDs, ["b"])
    watcher.sync(with: [Self.conversation(id: "b", status: .completed, title: "T")])
    XCTAssertTrue(watcher.watchedIDs.isEmpty, "A row resolved by another path is dropped")
  }
}
