import XCTest

@testable import Omi_Computer

final class PipeProcessRunnerTests: XCTestCase {
  func testDrainsLargeStdoutBeforeWaitingForExit() throws {
    let result = try PipeProcessRunner.run(
      executableURL: URL(fileURLWithPath: "/usr/bin/python3"),
      arguments: [
        "-c",
        "import sys; sys.stdout.write('x' * (1024 * 1024)); sys.stdout.flush()",
      ],
      timeoutSeconds: 5
    )

    XCTAssertEqual(result.terminationStatus, 0)
    XCTAssertEqual(result.stdout.count, 1024 * 1024)
    XCTAssertFalse(result.timedOut)
  }

  func testDrainsLargeStderrBeforeWaitingForExit() throws {
    let result = try PipeProcessRunner.run(
      executableURL: URL(fileURLWithPath: "/usr/bin/python3"),
      arguments: [
        "-c",
        "import sys; sys.stderr.write('x' * (1024 * 1024)); sys.stderr.flush()",
      ],
      timeoutSeconds: 5
    )

    XCTAssertEqual(result.terminationStatus, 0)
    XCTAssertEqual(result.stderr.count, 1024 * 1024)
    XCTAssertFalse(result.timedOut)
  }

  func testTimesOutHungProcessWithActionableError() {
    XCTAssertThrowsError(
      try PipeProcessRunner.run(
        executableURL: URL(fileURLWithPath: "/bin/sh"),
        arguments: ["-c", "sleep 5"],
        timeoutSeconds: 0.2,
        killGraceSeconds: 0.1
      )
    ) { error in
      let message = error.localizedDescription
      XCTAssertTrue(message.contains("timed out"), message)
    }
  }

  func testWritesStdinAndDrainsStdout() throws {
    let result = try PipeProcessRunner.run(
      executableURL: URL(fileURLWithPath: "/usr/bin/python3"),
      arguments: [
        "-c",
        "import sys; sys.stdout.write(sys.stdin.read().upper())",
      ],
      stdinData: Data("browser config".utf8),
      timeoutSeconds: 5
    )

    XCTAssertEqual(result.terminationStatus, 0)
    XCTAssertEqual(String(data: result.stdout, encoding: .utf8), "BROWSER CONFIG")
  }

  func testPassesEnvironmentOverrides() throws {
    let result = try PipeProcessRunner.run(
      executableURL: URL(fileURLWithPath: "/bin/sh"),
      arguments: ["-c", "printf %s \"$OMI_PIPE_PROCESS_TEST\""],
      environment: ["OMI_PIPE_PROCESS_TEST": "custom-env"],
      timeoutSeconds: 5
    )

    XCTAssertEqual(result.terminationStatus, 0)
    XCTAssertEqual(String(data: result.stdout, encoding: .utf8), "custom-env")
  }

  func testStopsWhenOutputExceedsTheCaptureLimit() {
    XCTAssertThrowsError(
      try PipeProcessRunner.run(
        executableURL: URL(fileURLWithPath: "/usr/bin/python3"),
        arguments: ["-c", "print('x' * 1000)"],
        timeoutSeconds: 5,
        maxOutputBytes: 32
      )
    ) { error in
      XCTAssertEqual(error.localizedDescription, "Helper process output exceeded the capture limit.")
    }
  }

  /// A grandchild that keeps stdout open makes the drain time out. The runner used to leave the
  /// readability handlers installed on that path (and on timeout/cancel/output-limit), and the
  /// handler -> process -> pipe cycle kept the pipe read FDs open forever.
  func testDrainTimeoutReleasesPipeFileDescriptors() throws {
    let baseline = Self.openFileDescriptorCount()
    XCTAssertThrowsError(
      try PipeProcessRunner.run(
        executableURL: URL(fileURLWithPath: "/bin/sh"),
        // The background sleep inherits stdout only; stderr hits EOF when sh exits.
        arguments: ["-c", "sleep 8 2>/dev/null & exit 0"],
        timeoutSeconds: 5
      )
    ) { error in
      XCTAssertEqual(error.localizedDescription, "Helper process exited before stdout finished draining.")
    }

    // Handle teardown runs on the dispatch source's cancel path, so allow it a moment to land.
    let deadline = Date().addingTimeInterval(2)
    while Self.openFileDescriptorCount() > baseline, Date() < deadline {
      // omi-test-quality: wall-clock-wait -- FD release happens on FileHandle's internal dispatch source cancel; there is no completion to await.
      Thread.sleep(forTimeInterval: 0.05)
    }
    XCTAssertLessThanOrEqual(Self.openFileDescriptorCount(), baseline)
  }

  func testTimeoutReleasesPipeFileDescriptors() {
    let baseline = Self.openFileDescriptorCount()
    for _ in 0..<5 {
      XCTAssertThrowsError(
        try PipeProcessRunner.run(
          executableURL: URL(fileURLWithPath: "/bin/sh"),
          arguments: ["-c", "sleep 5"],
          timeoutSeconds: 0.2,
          killGraceSeconds: 0.1
        )
      )
    }
    let deadline = Date().addingTimeInterval(2)
    while Self.openFileDescriptorCount() > baseline, Date() < deadline {
      // omi-test-quality: wall-clock-wait -- FD release happens on FileHandle's internal dispatch source cancel; there is no completion to await.
      Thread.sleep(forTimeInterval: 0.05)
    }
    XCTAssertLessThanOrEqual(Self.openFileDescriptorCount(), baseline)
  }

  private static func openFileDescriptorCount() -> Int {
    (try? FileManager.default.contentsOfDirectory(atPath: "/dev/fd").count) ?? 0
  }

  func testTerminatesWhenCancellationIsRequested() {
    XCTAssertThrowsError(
      try PipeProcessRunner.run(
        executableURL: URL(fileURLWithPath: "/bin/sh"),
        arguments: ["-c", "sleep 5"],
        timeoutSeconds: 5,
        cancellationCheck: { true }
      )
    ) { error in
      XCTAssertEqual(error.localizedDescription, "Helper process was cancelled.")
    }
  }
}
