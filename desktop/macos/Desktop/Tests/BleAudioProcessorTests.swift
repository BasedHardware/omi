import XCTest

@testable import Omi_Computer

#if DEBUG
  // omi-release-compile: this suite drives DEBUG-only test seams; the release-mode
  // notification regression step must compile the bundle without them.

  final class BleAudioProcessorTests: XCTestCase {
    override func setUp() {
      super.setUp()
      DesktopDiagnosticsManager.shared.resetForTests()
    }

    override func tearDown() {
      DesktopDiagnosticsManager.shared.resetForTests()
      super.tearDown()
    }

    func testDecodeFailureThresholdRecordsHealthAndNotifiesDelegate() throws {
      let processor = BleAudioProcessor(codec: .opusFS320)
      let delegate = DecodeFailureDelegate()
      processor.delegate = delegate

      for _ in 0..<10 {
        processor.processFrame(Data([0x00, 0x01, 0x02]))
      }

      XCTAssertEqual(delegate.failureCount, 1)

      let snapshot = try latestHealthSnapshot()
      XCTAssertEqual(snapshot["event"] as? String, "fallback_triggered")
      XCTAssertEqual(snapshot["area"] as? String, "ble_audio")
      XCTAssertEqual(snapshot["recovery_action"] as? String, "continue_raw_capture")
    }

    func testReassembledOmiFrameDecodeFailuresReachThreshold() {
      let processor = BleAudioProcessor(codec: .opus)
      let delegate = DecodeFailureDelegate()
      processor.delegate = delegate
      var packetIndex = 0

      // Each frame-id-0 packet completes the previously pending frame.
      for _ in 0..<11 {
        processor.processAudioData(Self.packet(index: &packetIndex, content: Self.undecodableFrame))
      }

      XCTAssertEqual(delegate.failureCount, 1)
      XCTAssertEqual(delegate.decodedFrameCount, 0)
    }

    func testReassembledOmiFrameDecodeSuccessResetsFailureCount() {
      let processor = BleAudioProcessor(codec: .opus)
      let delegate = DecodeFailureDelegate()
      processor.delegate = delegate
      var packetIndex = 0

      for _ in 0..<9 {
        processor.processAudioData(Self.packet(index: &packetIndex, content: Self.undecodableFrame))
      }
      processor.processAudioData(Self.packet(index: &packetIndex, content: Self.decodableFrame))
      for _ in 0..<9 {
        processor.processAudioData(Self.packet(index: &packetIndex, content: Self.undecodableFrame))
      }
      // Completes the 9th post-success failure: 9 + 9 failures never reach 10 in a row.
      processor.processAudioData(Self.packet(index: &packetIndex, content: Self.undecodableFrame))

      XCTAssertEqual(delegate.decodedFrameCount, 1)
      XCTAssertEqual(delegate.failureCount, 0)

      // One more consecutive failure reaches the threshold.
      processor.processAudioData(Self.packet(index: &packetIndex, content: Self.undecodableFrame))
      XCTAssertEqual(delegate.failureCount, 1)
    }

    /// Opus code-3 packet declaring zero frames: invalid per RFC 6716 §3.2.5.
    private static let undecodableFrame: [UInt8] = [0xb3, 0x00]
    /// CELT-only wideband 10 ms Opus packet (TOC 0xb0); CELT decodes any payload.
    private static let decodableFrame: [UInt8] = [0xb0] + [UInt8](repeating: 0x00, count: 39)

    /// Omi/OpenGlass BLE packet: [index_lo, index_hi, frame_id = 0, content...].
    private static func packet(index: inout Int, content: [UInt8]) -> Data {
      defer { index += 1 }
      return Data([UInt8(index & 0xff), UInt8((index >> 8) & 0xff), 0x00] + content)
    }

    private func latestHealthSnapshot() throws -> [String: Any] {
      let url = try XCTUnwrap(DesktopDiagnosticsManager.shared.writeDiagnosticsAttachment())
      defer { try? FileManager.default.removeItem(at: url) }
      let data = try Data(contentsOf: url)
      let root = try XCTUnwrap(JSONSerialization.jsonObject(with: data) as? [String: Any])
      let snapshots = try XCTUnwrap(root["snapshots"] as? [[String: Any]])
      return try XCTUnwrap(snapshots.last)
    }
  }

  private final class DecodeFailureDelegate: BleAudioProcessor.Delegate {
    var failureCount = 0
    var decodedFrameCount = 0

    func bleAudioProcessor(_ processor: BleAudioProcessor, didDecodeSamples samples: [Int16]) {
      decodedFrameCount += 1
    }

    func bleAudioProcessor(_ processor: BleAudioProcessor, didFailWithError error: Error) {
      failureCount += 1
    }
  }
#endif
