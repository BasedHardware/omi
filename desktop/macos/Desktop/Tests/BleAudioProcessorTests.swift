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
        processor.processAudioData(Self.packet(index: &packetIndex, content: Self.undecodableFrame), framing: .packet)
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
        processor.processAudioData(Self.packet(index: &packetIndex, content: Self.undecodableFrame), framing: .packet)
      }
      processor.processAudioData(Self.packet(index: &packetIndex, content: Self.decodableFrame), framing: .packet)
      for _ in 0..<9 {
        processor.processAudioData(Self.packet(index: &packetIndex, content: Self.undecodableFrame), framing: .packet)
      }
      // Completes the 9th post-success failure: 9 + 9 failures never reach 10 in a row.
      processor.processAudioData(Self.packet(index: &packetIndex, content: Self.undecodableFrame), framing: .packet)

      XCTAssertEqual(delegate.decodedFrameCount, 1)
      XCTAssertEqual(delegate.failureCount, 0)

      // One more consecutive failure reaches the threshold.
      processor.processAudioData(Self.packet(index: &packetIndex, content: Self.undecodableFrame), framing: .packet)
      XCTAssertEqual(delegate.failureCount, 1)
    }

    // MARK: - Wire framing (contracts/parity/ble_audio_framing.json)

    func testFramingFollowsDeviceNotCodec() {
      // CV1 and Plaud both report .opusFS320; neither may take Fieldy's 40-byte cut.
      XCTAssertEqual(DeviceType.omi.bleWireFraming, .packet)
      XCTAssertEqual(DeviceType.openglass.bleWireFraming, .packet)
      XCTAssertNil(DeviceType.plaud.bleWireFraming)
      XCTAssertEqual(DeviceType.fieldy.bleWireFraming, .fixed(40))
      XCTAssertEqual(DeviceType.friendPendant.bleWireFraming, .fixed(30))
    }

    func testCV1PacketFramedOpusIsDecodedWholeNotSlicedAt40() {
      // Before the fix BleAudioService sent codec 21 through the 40-byte cut: two
      // notifications became two 40-byte slices (headers included) and two dropped tails.
      let processor = BleAudioProcessor(codec: .opusFS320)
      let payload: [UInt8] = [0xb8] + [UInt8](repeating: 0x00, count: 49)
      var packetIndex = 0

      processor.processAudioData(Self.packet(index: &packetIndex, content: payload), framing: .packet)
      XCTAssertEqual(processor.getStatistics().frames, 0, "a 50-byte packet waits for the next fragment 0")
      processor.processAudioData(Self.packet(index: &packetIndex, content: payload), framing: .packet)
      XCTAssertEqual(processor.getStatistics().frames, 1, "one 50-byte packet, not a 40-byte slice")
    }

    func testFieldyFixedFramingStillCutsAt40() {
      let frames = BlePacketReassembler.fixedFrames(Data(repeating: 0xb8, count: 50), frameSize: 40)
      XCTAssertEqual(frames.map(\.count), [40])
    }

    func testSharedFramingContractVectors() throws {
      let fixture = try Self.framingFixture()
      let cases = try XCTUnwrap(fixture["cases"] as? [[String: Any]])
      XCTAssertGreaterThanOrEqual(cases.count, 5)
      for testCase in cases {
        let name = try XCTUnwrap(testCase["name"] as? String)
        let buffers = try XCTUnwrap(testCase["buffers"] as? [String]).map(Self.hex)
        let expected = try XCTUnwrap(testCase["expected_packets"] as? [String]).map(Self.hex)
        let deviceType = try XCTUnwrap(DeviceType(rawValue: try XCTUnwrap(testCase["device"] as? String)))
        var packets: [Data] = []
        switch deviceType.bleWireFraming {
        case .packet:
          var reassembler = BlePacketReassembler(
            frameLength: try XCTUnwrap(testCase["frame_length"] as? Int))
          for buffer in buffers { packets += reassembler.push(buffer) }
          if !reassembler.pending.isEmpty { packets.append(Data(reassembler.pending)) }
          XCTAssertEqual(reassembler.lostPackets, 0, name)
        case .fixed(let size):
          XCTAssertEqual(testCase["frame_size"] as? Int, size, name)
          for buffer in buffers { packets += BlePacketReassembler.fixedFrames(buffer, frameSize: size) }
        case nil:
          XCTAssertEqual(testCase["framing"] as? String, "whole", name)
          packets = buffers
        }
        XCTAssertEqual(packets, expected, name)
      }
    }

    private static func framingFixture() throws -> [String: Any] {
      let repositoryRoot = URL(fileURLWithPath: #filePath)
        .deletingLastPathComponent()  // Tests
        .deletingLastPathComponent()  // Desktop
        .deletingLastPathComponent()  // macos
        .deletingLastPathComponent()  // desktop
        .deletingLastPathComponent()  // repo root
      let url = repositoryRoot.appendingPathComponent("contracts/parity/ble_audio_framing.json")
      return try XCTUnwrap(
        try JSONSerialization.jsonObject(with: Data(contentsOf: url)) as? [String: Any])
    }

    private static func hex(_ string: String) throws -> Data {
      var data = Data(capacity: string.count / 2)
      var index = string.startIndex
      while index < string.endIndex {
        let next = string.index(index, offsetBy: 2)
        data.append(try XCTUnwrap(UInt8(string[index..<next], radix: 16)))
        index = next
      }
      return data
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
