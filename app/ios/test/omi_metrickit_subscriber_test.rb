# frozen_string_literal: true

require 'minitest/autorun'
require 'open3'
require 'tmpdir'

class OmiMetricKitSubscriberTest < Minitest::Test
  SAFE_SINKS = File.expand_path('../Runner/SafeFoundationSinks.swift', __dir__)
  SUBSCRIBER = File.expand_path('../Runner/PowerMetrics/OmiMetricKitSubscriber.swift', __dir__)

  def test_iphoneos_typecheck_succeeds
    %w[arm64-apple-ios15.1 arm64-apple-ios16.0].each do |target|
      stdout, stderr, status = Open3.capture3(
        'xcrun', '--sdk', 'iphoneos', 'swiftc', '-typecheck',
        '-target', target,
        SAFE_SINKS, SUBSCRIBER
      )
      assert status.success?, "iPhoneOS swiftc typecheck (#{target}) failed:\n#{stdout}\n#{stderr}"
    end
  end

  def test_disk_ring_sanitization_and_crashlytics_forwarding
    Dir.mktmpdir('omi-metrickit-subscriber') do |directory|
      harness = File.join(directory, 'main.swift')
      binary = File.join(directory, 'metrickit-test')
      File.write(harness, <<~SWIFT)
        import Foundation

        let tempDir = FileManager.default.temporaryDirectory
          .appendingPathComponent("omi-mk-\\(UUID().uuidString)", isDirectory: true)
        defer { try? FileManager.default.removeItem(at: tempDir) }

        let suite = "omi-mk-suite-\\(UUID().uuidString)"
        guard let defaults = UserDefaults(suiteName: suite) else { fatalError("missing suite") }
        defer { defaults.removePersistentDomain(forName: suite) }

        // 1. Termination reason parser: strict allow-list, drops arbitrary text / PII / paths.
        let watchdog = OmiMetricKitSubscriber.parseTerminationReason(
          "Namespace SPRINGBOARD, Code 0x8BADF00D\\nUser /Users/alice/secret.wav email=alice@example.com"
        )
        precondition(watchdog?.namespace == "SPRINGBOARD", "expected SPRINGBOARD")
        precondition(watchdog?.code == "0x8badf00d", "expected lowercase hex code")

        let lockedFile = OmiMetricKitSubscriber.parseTerminationReason(
          "Namespace RUNNINGBOARD, Code 0xdead10cc"
        )
        precondition(lockedFile?.namespace == "RUNNINGBOARD" && lockedFile?.code == "0xdead10cc")

        let signalAbort = OmiMetricKitSubscriber.parseTerminationReason(
          "Namespace SIGNAL, Code 6 Abort trap: 6"
        )
        precondition(signalAbort?.namespace == "SIGNAL" && signalAbort?.code == "6")

        precondition(OmiMetricKitSubscriber.parseTerminationReason("freeform user message with no namespace") == nil)
        precondition(OmiMetricKitSubscriber.parseTerminationReason(nil) == nil)

        // 2. Call stack tree parser: prefers threadAttributed, picks highest sampleCount child,
        // strips full paths, validates UUIDs, caps depth.
        let treeJSON = #"""
        {
          "callStackPerThread": true,
          "callStacks": [
            {
              "threadAttributed": false,
              "callStackRootFrames": [
                {
                  "binaryName": "OtherThread",
                  "offsetIntoBinaryTextSegment": 16,
                  "sampleCount": 1
                }
              ]
            },
            {
              "threadAttributed": true,
              "callStackRootFrames": [
                {
                  "binaryName": "/var/containers/Bundle/Application/UUID/Runner.app/Runner",
                  "binaryUUID": "12345678-1234-1234-1234-1234567890ab",
                  "offsetIntoBinaryTextSegment": 4096,
                  "sampleCount": 5,
                  "subFrames": [
                    {
                      "binaryName": "ColdBranch",
                      "offsetIntoBinaryTextSegment": 32,
                      "sampleCount": 1
                    },
                    {
                      "binaryName": "Flutter",
                      "binaryUUID": "not-a-uuid-at-all!",
                      "offsetIntoBinaryTextSegment": 256,
                      "sampleCount": 9
                    }
                  ]
                }
              ]
            }
          ]
        }
        """#
        let frames = OmiMetricKitSubscriber.parseCallStackTreeJSON(Data(treeJSON.utf8), maxFrames: 12)
        precondition(frames.count == 2, "expected 2 frames, got \\(frames.count)")
        precondition(frames[0].binary == "Runner", "expected basename Runner, got \\(frames[0].binary)")
        precondition(frames[0].offset == 4096)
        precondition(frames[0].uuid == "12345678-1234-1234-1234-1234567890AB")
        precondition(frames[0].formatted == "Runner+0x1000")
        precondition(frames[1].binary == "Flutter")
        precondition(frames[1].uuid == nil, "invalid UUID must be dropped")
        precondition(frames[1].formatted == "Flutter+0x100")

        // Malformed / oversized / negative-offset JSON fails closed.
        precondition(OmiMetricKitSubscriber.parseCallStackTreeJSON(Data("{bad".utf8)).isEmpty)
        let negJSON = #"{"callStacks":[{"threadAttributed":true,"callStackRootFrames":[{"binaryName":"Runner","offsetIntoBinaryTextSegment":-5}]}]}"#
        precondition(OmiMetricKitSubscriber.parseCallStackTreeJSON(Data(negJSON.utf8)).isEmpty)

        // 3. Disk-ring persistence survives crash loop (reinstantiation before Dart drains),
        // bounded to maxPayloads=3 and maxDiagnostics=5, and defers Crashlytics until ready.
        let fixedNow = Date(timeIntervalSince1970: 1_767_225_600) // 2026-01-01T00:00:00Z
        let nowMs: Int64 = 1_767_225_600_000
        var crashlyticsIsReady = false
        var reported: [OmiMetricKitSubscriber.CrashlyticsDiagnosticReport] = []
        let sub1 = OmiMetricKitSubscriber(
          defaults: defaults,
          storageDirectory: tempDir,
          now: { fixedNow },
          crashlyticsReady: { crashlyticsIsReady },
          crashlyticsReporter: { reported.append($0) }
        )

        for i in 1...5 {
          sub1.enqueue([["window_start_ms": nowMs - Int64((6 - i) * 1000), "window_end_ms": nowMs - Int64((5 - i) * 1000), "exit_fg_memory_limit": Int64(i)]])
        }
        for i in 1...7 {
          sub1.enqueueDiagnostics([[
            "diagnostic_id": "diag-\\(i)",
            "kind": "crash",
            "window_start_ms": nowMs - 2000,
            "window_end_ms": nowMs - 1000,
            "termination_namespace": "SPRINGBOARD",
            "termination_code": "0x8badf00d",
            "app_build": "1996",
            "os_version": "iOS 27.2.1",
            "top_uuid": "12345678-1234-1234-1234-1234567890AB",
            "frames": ["Runner+0x1000", "Flutter+0x100"],
          ]])
        }
        // Crashlytics was not ready yet, so nothing reported yet.
        precondition(reported.isEmpty, "expected deferred Crashlytics reporting")
        sub1.waitForDiskIO()

        // Simulate crash loop -> fresh process instantiates subscriber from same disk directory.
        let sub2 = OmiMetricKitSubscriber(
          defaults: defaults,
          storageDirectory: tempDir,
          now: { fixedNow },
          crashlyticsReady: { crashlyticsIsReady },
          crashlyticsReporter: { reported.append($0) }
        )

        // Crashlytics comes online early in startup -> flushes the 5 persisted diagnostics once.
        crashlyticsIsReady = true
        sub2.flushCrashlyticsDiagnostics()
        precondition(reported.count == 5, "expected 5 Crashlytics reports, got \\(reported.count)")
        precondition(reported[0].id == "diag-3", "oldest beyond cap 5 should be evicted")
        precondition(reported[0].name == "MetricKit.crash")
        precondition(reported[0].reason.contains("ns=SPRINGBOARD code=0x8badf00d"))
        precondition(reported[0].frames.first?.symbol == "Runner+0x1000")
        precondition(reported[0].frames.first?.file == "12345678-1234-1234-1234-1234567890AB")

        // Re-flushing must not duplicate already-reported diagnostics.
        sub2.flushCrashlyticsDiagnostics()
        precondition(reported.count == 5, "second flush must not duplicate")

        // Dart drains persisted metric & diagnostic rings (capped at 3 and 5).
        let takenMetrics = sub2.take()
        precondition(takenMetrics.count == 3, "expected 3 persisted metrics, got \\(takenMetrics.count)")
        precondition((takenMetrics.first?["exit_fg_memory_limit"] as? NSNumber)?.int64Value == 3)
        precondition(sub2.take().isEmpty, "metrics drain once")

        let takenDiags = sub2.takeDiagnostics()
        precondition(takenDiags.count == 5, "expected 5 persisted diagnostics, got \\(takenDiags.count)")
        precondition(sub2.takeDiagnostics().isEmpty, "diagnostics drain once")
        sub2.waitForDiskIO()

        // Fresh process after drain sees empty rings.
        crashlyticsIsReady = false
        let sub3 = OmiMetricKitSubscriber(
          defaults: defaults,
          storageDirectory: tempDir,
          now: { fixedNow },
          crashlyticsReady: { crashlyticsIsReady },
          crashlyticsReporter: { reported.append($0) }
        )
        precondition(sub3.take().isEmpty && sub3.takeDiagnostics().isEmpty)
        sub3.flushCrashlyticsDiagnostics()
        precondition(reported.count == 5)

        // 4. Consent off wipes RAM and disk immediately and drops new deliveries.
        sub3.enqueue([["window_start_ms": nowMs - 2000, "window_end_ms": nowMs - 1000]])
        sub3.enqueueDiagnostics([["diagnostic_id": "drop-me", "kind": "hang", "window_start_ms": nowMs - 2000, "window_end_ms": nowMs - 1000]])
        sub3.setCollection(false)
        precondition(sub3.take().isEmpty && sub3.takeDiagnostics().isEmpty)
        crashlyticsIsReady = true
        sub3.enqueue([["window_start_ms": nowMs - 2000, "window_end_ms": nowMs - 1000]])
        sub3.enqueueDiagnostics([["diagnostic_id": "drop-me-2", "kind": "crash", "window_start_ms": nowMs - 2000, "window_end_ms": nowMs - 1000]])
        sub3.waitForDiskIO()
        let sub4 = OmiMetricKitSubscriber(
          defaults: defaults,
          storageDirectory: tempDir,
          now: { fixedNow },
          crashlyticsReady: { true },
          crashlyticsReporter: { reported.append($0) }
        )
        precondition(sub4.take().isEmpty && sub4.takeDiagnostics().isEmpty)
        sub4.flushCrashlyticsDiagnostics()
        precondition(reported.count == 5, "consent-off must block Crashlytics too")

        // 5. Clear (identity switch) wipes RAM and disk while preserving collection=true.
        crashlyticsIsReady = false
        let sub4b = OmiMetricKitSubscriber(
          defaults: defaults,
          storageDirectory: tempDir,
          now: { fixedNow },
          crashlyticsReady: { crashlyticsIsReady },
          crashlyticsReporter: { reported.append($0) }
        )
        sub4b.setCollection(true)
        sub4b.enqueue([["window_start_ms": nowMs - 2000, "window_end_ms": nowMs - 1000]])
        sub4b.enqueueDiagnostics([["diagnostic_id": "other-acct", "kind": "crash", "window_start_ms": nowMs - 2000, "window_end_ms": nowMs - 1000]])
        sub4b.clear()
        sub4b.waitForDiskIO()
        let sub5 = OmiMetricKitSubscriber(
          defaults: defaults,
          storageDirectory: tempDir,
          now: { fixedNow },
          crashlyticsReady: { true },
          crashlyticsReporter: { reported.append($0) }
        )
        precondition(sub5.take().isEmpty && sub5.takeDiagnostics().isEmpty)
        sub5.flushCrashlyticsDiagnostics()
        precondition(reported.count == 5, "clear must wipe pending Crashlytics queue too")

        // 6. Entries older than 7 days expire on reload so stale disk state never lingers.
        let eightDaysMs: Int64 = 8 * 24 * 60 * 60 * 1000
        sub5.enqueue([["window_start_ms": nowMs - eightDaysMs - 1000, "window_end_ms": nowMs - eightDaysMs]])
        sub5.waitForDiskIO()
        let sub6 = OmiMetricKitSubscriber(
          defaults: defaults,
          storageDirectory: tempDir,
          now: { fixedNow },
          crashlyticsReady: { true },
          crashlyticsReporter: { reported.append($0) }
        )
        precondition(sub6.take().isEmpty, "entries older than 7d must expire on load")
      SWIFT
      stdout, stderr, compile = Open3.capture3('swiftc', SAFE_SINKS, SUBSCRIBER, harness, '-o', binary)
      assert compile.success?, "swiftc host compile failed:\n#{stdout}\n#{stderr}"
      stdout, stderr, run = Open3.capture3(binary)
      assert run.success?, "subscriber assertions failed:\n#{stdout}\n#{stderr}"
    end
  end
end
