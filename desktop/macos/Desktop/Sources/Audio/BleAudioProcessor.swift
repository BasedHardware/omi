import Combine
import Foundation
import os.log

// MARK: - BLE Audio Processor

/// Processes audio data from BLE devices
/// Handles frame reassembly, codec decoding, and integration with transcription
/// Ported from: omi/app/lib/utils/audio/wav_bytes.dart (WavBytesUtil)
final class BleAudioProcessor {

  // MARK: - Types

  /// Audio frame with metadata
  struct AudioFrame {
    let pcmSamples: [Int16]
    let timestamp: Date
    let frameIndex: Int
  }

  /// Delegate for receiving decoded audio
  protocol Delegate: AnyObject {
    /// Called when PCM audio samples are ready
    func bleAudioProcessor(_ processor: BleAudioProcessor, didDecodeSamples samples: [Int16])

    /// Called when audio decoding fails
    func bleAudioProcessor(_ processor: BleAudioProcessor, didFailWithError error: Error)
  }

  // MARK: - Properties

  weak var delegate: Delegate?

  /// Publisher for decoded PCM samples (alternative to delegate)
  var pcmSamplesPublisher: AnyPublisher<[Int16], Never> {
    pcmSamplesSubject.eraseToAnyPublisher()
  }

  /// Publisher for raw PCM data (as bytes, for TranscriptionService)
  var pcmDataPublisher: AnyPublisher<Data, Never> {
    pcmSamplesSubject
      .map { samples in
        // Convert Int16 samples to Data (little-endian)
        var data = Data(capacity: samples.count * 2)
        for sample in samples {
          var s = sample
          data.append(Data(bytes: &s, count: 2))
        }
        return data
      }
      .eraseToAnyPublisher()
  }

  private let logger = Logger(subsystem: "me.omi.desktop", category: "BleAudioProcessor")
  private let pcmSamplesSubject = PassthroughSubject<[Int16], Never>()

  // Codec and decoder
  private var codec: BleAudioCodec
  private var decoder: AudioCodecDecoder?

  // Frame reassembly state (for multi-packet frames)
  private var reassembler: BlePacketReassembler

  // Statistics
  private var totalFramesProcessed: Int = 0
  private var totalBytesProcessed: Int = 0

  // MARK: - Initialization

  init(codec: BleAudioCodec) {
    self.codec = codec
    self.decoder = AudioDecoderFactory.createDecoder(for: codec)
    self.reassembler = BlePacketReassembler(frameLength: codec.frameLengthInBytes)

    if decoder == nil && codec != .unknown {
      logger.warning("No decoder available for codec: \(codec.name)")
    } else {
      logger.info("BleAudioProcessor initialized for codec: \(codec.name)")
    }
  }

  // MARK: - Public Methods

  /// Update the codec (e.g., after reading from device)
  func updateCodec(_ newCodec: BleAudioCodec) {
    guard newCodec != codec else { return }

    codec = newCodec
    decoder = AudioDecoderFactory.createDecoder(for: newCodec)
    reassembler.frameLength = newCodec.frameLengthInBytes
    reset()

    logger.info("Codec updated to: \(newCodec.name)")
  }

  /// Process one BLE buffer with the framing its device uses (`DeviceType.bleWireFraming`).
  /// Shared vectors: `contracts/parity/ble_audio_framing.json`.
  func processAudioData(_ data: Data, framing: BleWireFraming) {
    guard !data.isEmpty else { return }

    totalBytesProcessed += data.count

    switch framing {
    case .packet:
      // Omi/OpenGlass (CV1 codec 21, DevKit codec 20): [u16 index][u8 fragment][opus...]
      for frame in reassembler.push(data) {
        processFrame(frame)
      }
    case .fixed(let frameSize):
      // Fieldy (40-byte Opus), Friend Pendant (30-byte LC3)
      for frame in BlePacketReassembler.fixedFrames(data, frameSize: frameSize) {
        processFrame(frame)
      }
    }
  }

  /// Process a complete audio frame (already extracted from BLE packets)
  /// Use this for devices that pre-extract frames (Fieldy, Limitless)
  func processFrame(_ frame: Data) {
    guard !frame.isEmpty else { return }

    totalFramesProcessed += 1

    if let decoder = decoder {
      if let samples = decoder.decode(frame) {
        deliverSamples(samples)
        decodeFailures = 0  // Reset failure counter on success
      } else {
        handleDecodeFailure(frame)
      }
    } else {
      // No decoder - try to pass through as PCM
      if codec.isPCM {
        if let passthrough = PCMPassthroughDecoder(codec: codec).decode(frame) {
          deliverSamples(passthrough)
        }
      } else {
        logger.warning("No decoder available for codec: \(self.codec.name)")
      }
    }
  }

  /// Track consecutive decode failures
  private var decodeFailures = 0
  private let maxDecodeFailures = 10

  /// Handle decode failure with logging and fallback
  private func handleDecodeFailure(_ frame: Data) {
    decodeFailures += 1

    if decodeFailures == 1 {
      // Log first failure with frame details
      let preview = frame.prefix(16).map { String(format: "%02x", $0) }.joined(separator: " ")
      logger.warning("Decode failed. Frame size: \(frame.count), preview: \(preview)")
    } else if decodeFailures == maxDecodeFailures {
      let error = NSError(
        domain: "BleAudioProcessor",
        code: 1,
        userInfo: [NSLocalizedDescriptionKey: "Too many consecutive decode failures"])
      logger.error("Too many consecutive decode failures (\(self.decodeFailures)). Check codec compatibility.")
      log(
        "BleAudioProcessor: decode degraded "
          + "(failure_class=ble_decode_degraded recovery_action=continue_raw_capture recovery_result=degraded)")
      logError("BleAudioProcessor: decode degraded", error: error)
      DesktopDiagnosticsManager.shared.recordBleDecodeDegraded(
        codec: codec.name,
        failures: decodeFailures
      )
      delegate?.bleAudioProcessor(self, didFailWithError: error)
    }

    // For Opus, validate TOC byte
    if codec.isOpus && !frame.isEmpty {
      let toc = frame[0]
      if !isValidOpusToc(toc) {
        logger.debug("Invalid Opus TOC: 0x\(String(format: "%02x", toc))")
      }
    }
  }

  /// Check if byte is a valid Opus TOC byte
  private func isValidOpusToc(_ byte: UInt8) -> Bool {
    [0x78, 0xb8, 0xf8, 0x70, 0xb0, 0xf0].contains(byte)
  }

  /// Process multiple frames at once
  func processFrames(_ frames: [Data]) {
    for frame in frames {
      processFrame(frame)
    }
  }

  /// Reset processor state (call when starting new recording session)
  func reset() {
    reassembler.reset()
    decoder?.reset()
    logger.debug("Processor reset")
  }

  /// Get processing statistics
  func getStatistics() -> (frames: Int, bytes: Int, lostPackets: Int) {
    (totalFramesProcessed, totalBytesProcessed, reassembler.lostPackets)
  }

  // MARK: - Private Methods

  /// Deliver decoded samples to delegate and publisher
  private func deliverSamples(_ samples: [Int16]) {
    guard !samples.isEmpty else { return }

    // Send to publisher
    pcmSamplesSubject.send(samples)

    // Send to delegate
    delegate?.bleAudioProcessor(self, didDecodeSamples: samples)
  }
}

// MARK: - Wire framing

/// How a device frames Opus/LC3 bytes on its BLE characteristic. Pick it from the
/// device type, never from the codec: CV1 (codec 21) and Plaud both report `.opusFS320`.
enum BleWireFraming: Equatable {
  /// `[u16 index LE][u8 fragment][payload]`; fragment 0 starts a packet (Omi CV1, DevKit, OpenGlass).
  case packet
  /// Back-to-back frames of this many bytes; a shorter tail is dropped (Fieldy 40, Friend Pendant 30).
  case fixed(Int)
}

extension DeviceType {
  /// The wire framing of this device's audio buffers; nil when each buffer is already one frame.
  var bleWireFraming: BleWireFraming? {
    switch self {
    case .omi, .openglass, .frame, .appleWatch:
      return .packet  // [u16 index][u8 fragment][payload]; CV1 codec 21 included
    case .fieldy:
      return .fixed(40)  // six 40-byte Opus frames per notification
    case .friendPendant:
      return .fixed(30)  // 30-byte LC3 frames
    case .plaud, .bee, .limitless:
      return nil  // the connection already yields one frame per buffer (Plaud: 80-byte Opus)
    }
  }
}

/// Packet reassembler for `BleWireFraming.packet`, with no decoder attached.
/// Ported from Flutter's `WavBytesUtil.storeFramePacket()`; shared vectors in
/// `contracts/parity/ble_audio_framing.json`.
struct BlePacketReassembler {
  /// A pending packet of at least this many bytes completes without waiting for the next fragment 0.
  var frameLength: Int
  /// The packet still being assembled; the next fragment 0 (or reaching `frameLength`) completes it.
  private(set) var pending: [UInt8] = []
  private(set) var lostPackets = 0
  private var lastPacketIndex = -1
  private var lastFrameId = -1

  init(frameLength: Int) {
    self.frameLength = frameLength
  }

  /// Feed one notification. Returns the packets it completed, in order.
  mutating func push(_ data: Data) -> [Data] {
    // Minimum packet structure: 2 bytes index + 1 byte frame ID + content
    let bytes = [UInt8](data)
    guard bytes.count >= 3 else { return [] }

    let packetIndex = Int(bytes[0]) | (Int(bytes[1]) << 8)
    let frameId = Int(bytes[2])
    let content = bytes[3...]
    var completed: [Data] = []

    // The index is a u16: 65535 is followed by 0, not a gap.
    if lastPacketIndex >= 0 && packetIndex != (lastPacketIndex + 1) & 0xFFFF {
      let lost = (packetIndex - lastPacketIndex - 1) & 0xFFFF
      if lost < 100 {  // Sanity check
        lostPackets += lost
      }
      // Reset state on packet loss
      pending = []
      lastFrameId = -1
    }
    lastPacketIndex = packetIndex

    if frameId == 0 {
      // Start of a new packet completes the previous one
      if !pending.isEmpty {
        completed.append(Data(pending))
      }
      pending = Array(content)
      lastFrameId = 0
    } else if frameId == lastFrameId + 1 {
      pending.append(contentsOf: content)
      lastFrameId = frameId
    } else {
      // Fragment mismatch - drop the packet
      pending = []
      lastFrameId = -1
    }

    if pending.count >= frameLength {
      completed.append(Data(pending))
      pending = []
      lastFrameId = -1
    }
    return completed
  }

  mutating func reset() {
    lastPacketIndex = -1
    lastFrameId = -1
    pending = []
  }

  /// Back-to-back `frameSize` frames; a shorter tail is dropped.
  static func fixedFrames(_ data: Data, frameSize: Int) -> [Data] {
    guard frameSize > 0 else { return [] }
    var frames: [Data] = []
    var offset = data.startIndex
    while offset + frameSize <= data.endIndex {
      frames.append(data.subdata(in: offset..<(offset + frameSize)))
      offset += frameSize
    }
    return frames
  }
}

// MARK: - Audio Data Utilities

extension BleAudioProcessor {

  /// Convert PCM samples to Data (little-endian Int16)
  static func samplesToData(_ samples: [Int16]) -> Data {
    var data = Data(capacity: samples.count * 2)
    for sample in samples {
      var s = sample
      data.append(Data(bytes: &s, count: 2))
    }
    return data
  }

  /// Convert Data to PCM samples (little-endian Int16)
  static func dataToSamples(_ data: Data) -> [Int16] {
    let count = data.count / 2
    var samples = [Int16](repeating: 0, count: count)
    data.withUnsafeBytes { bytes in
      let int16Ptr = bytes.bindMemory(to: Int16.self)
      for i in 0..<count {
        samples[i] = int16Ptr[i]
      }
    }
    return samples
  }

  /// Create WAV header for PCM data
  static func createWavHeader(dataLength: Int, sampleRate: Int = 16000, channels: Int = 1, bitsPerSample: Int = 16)
    -> Data
  {
    var header = Data(capacity: 44)

    let byteRate = sampleRate * channels * (bitsPerSample / 8)
    let blockAlign = channels * (bitsPerSample / 8)

    // RIFF header
    header.append(contentsOf: "RIFF".utf8)
    header.append(contentsOf: withUnsafeBytes(of: UInt32(36 + dataLength).littleEndian) { Array($0) })
    header.append(contentsOf: "WAVE".utf8)

    // fmt subchunk
    header.append(contentsOf: "fmt ".utf8)
    header.append(contentsOf: withUnsafeBytes(of: UInt32(16).littleEndian) { Array($0) })  // Subchunk1Size
    header.append(contentsOf: withUnsafeBytes(of: UInt16(1).littleEndian) { Array($0) })  // AudioFormat (PCM)
    header.append(contentsOf: withUnsafeBytes(of: UInt16(channels).littleEndian) { Array($0) })
    header.append(contentsOf: withUnsafeBytes(of: UInt32(sampleRate).littleEndian) { Array($0) })
    header.append(contentsOf: withUnsafeBytes(of: UInt32(byteRate).littleEndian) { Array($0) })
    header.append(contentsOf: withUnsafeBytes(of: UInt16(blockAlign).littleEndian) { Array($0) })
    header.append(contentsOf: withUnsafeBytes(of: UInt16(bitsPerSample).littleEndian) { Array($0) })

    // data subchunk
    header.append(contentsOf: "data".utf8)
    header.append(contentsOf: withUnsafeBytes(of: UInt32(dataLength).littleEndian) { Array($0) })

    return header
  }

  /// Create complete WAV file data from PCM samples
  static func createWavData(samples: [Int16], sampleRate: Int = 16000, channels: Int = 1) -> Data {
    let pcmData = samplesToData(samples)
    let header = createWavHeader(dataLength: pcmData.count, sampleRate: sampleRate, channels: channels)
    return header + pcmData
  }
}

// MARK: - Integration with Device Connections

extension BleAudioProcessor {

  /// Create a processor for a specific device type
  static func forDevice(_ deviceType: DeviceType) -> BleAudioProcessor {
    // Default codec based on device type
    let defaultCodec: BleAudioCodec
    switch deviceType {
    case .omi, .openglass:
      defaultCodec = .opus  // Will be updated after reading from device
    case .plaud, .limitless:
      defaultCodec = .opusFS320
    case .bee:
      defaultCodec = .aac
    case .fieldy:
      defaultCodec = .opusFS320
    case .friendPendant:
      defaultCodec = .lc3FS1030
    case .frame, .appleWatch:
      defaultCodec = .pcm16
    }

    return BleAudioProcessor(codec: defaultCodec)
  }
}
