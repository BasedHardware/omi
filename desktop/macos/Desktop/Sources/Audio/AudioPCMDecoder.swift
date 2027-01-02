// Shared CoreAudio input negotiation and mono decoding for microphone and system capture.
// Use the hardware readback and buffer layout even when the device refuses Float32.
@preconcurrency import AVFoundation
@preconcurrency import CoreAudio

enum AudioInputStream {
  /// Request Float32 once per setup. Only the readback describes what the IOProc will receive.
  static func getStreamFormat(for deviceID: AudioObjectID) -> AudioStreamBasicDescription? {
    var address = AudioObjectPropertyAddress(
      mSelector: kAudioDevicePropertyStreamFormat, mScope: kAudioDevicePropertyScopeInput,
      mElement: kAudioObjectPropertyElementMain)
    let size = UInt32(MemoryLayout<AudioStreamBasicDescription>.size)
    func read() -> AudioStreamBasicDescription? {
      var format = AudioStreamBasicDescription()
      var length = size
      guard AudioObjectGetPropertyData(deviceID, &address, 0, nil, &length, &format) == noErr,
        length == size
      else { return nil }
      return format
    }

    guard let actual = read(), actual.mSampleRate.isFinite, actual.mSampleRate > 0,
      actual.mChannelsPerFrame > 0
    else { return nil }
    guard actual.mFormatID == kAudioFormatLinearPCM,
      actual.mFormatFlags & kAudioFormatFlagIsFloat == 0 || actual.mBitsPerChannel != 32,
      let requested = AVAudioFormat(
        commonFormat: .pcmFormatFloat32, sampleRate: actual.mSampleRate, channels: actual.mChannelsPerFrame,
        interleaved: actual.mFormatFlags & kAudioFormatFlagIsNonInterleaved == 0)
    else { return actual }
    let status = AudioObjectSetPropertyData(deviceID, &address, 0, nil, size, requested.streamDescription)
    return read() ?? (status == noErr ? nil : actual)
  }
}

/// Borrows the IOProc buffers for one callback. Decode directly into the converter's mono buffer.
struct AudioPCMDecoder {
  private let left: UnsafeRawBufferPointer
  private let right: UnsafeRawBufferPointer?
  private let strideBytes: Int
  private let rightOffset: Int
  private let sampleBytes: Int
  private let flags: AudioFormatFlags
  private let bits: Int
  let frameCount: AVAudioFrameCount

  init?(_ input: UnsafePointer<AudioBufferList>, format: AudioStreamBasicDescription) {
    let buffers = UnsafeMutableAudioBufferListPointer(UnsafeMutablePointer(mutating: input))
    let flags = format.mFormatFlags
    let planar = flags & kAudioFormatFlagIsNonInterleaved != 0
    let channels = Int(format.mChannelsPerFrame)
    let bufferChannels = planar ? 1 : channels
    let frameBytes = Int(format.mBytesPerFrame)
    guard format.mFormatID == kAudioFormatLinearPCM, format.mSampleRate.isFinite, format.mSampleRate > 0,
      channels > 0, frameBytes > 0, frameBytes % bufferChannels == 0,
      let first = buffers.first, first.mNumberChannels == bufferChannels, let data = first.mData,
      first.mDataByteSize > 0, Int(first.mDataByteSize) % frameBytes == 0
    else { return nil }

    let width = frameBytes / bufferChannels
    let bits = Int(format.mBitsPerChannel)
    if flags & kAudioFormatFlagIsFloat != 0 {
      guard bits == 32, width == 4 else { return nil }
    } else {
      guard flags & kAudioFormatFlagIsSignedInteger != 0 else { return nil }
      switch (bits, width) {
      case (16, 2), (24, 3), (32, 4): break
      case (24, 4) where flags & kAudioFormatFlagIsPacked == 0: break
      default: return nil
      }
    }

    let left = UnsafeRawBufferPointer(start: data, count: Int(first.mDataByteSize))
    self.left = left
    if channels > 1 && planar {
      guard buffers.count >= 2, buffers[1].mNumberChannels == 1,
        buffers[1].mDataByteSize == first.mDataByteSize, let second = buffers[1].mData
      else { return nil }
      right = UnsafeRawBufferPointer(start: second, count: left.count)
    } else {
      right = channels > 1 ? left : nil
    }
    rightOffset = planar ? 0 : width
    strideBytes = frameBytes
    sampleBytes = width
    self.bits = bits
    self.flags = flags
    frameCount = first.mDataByteSize / format.mBytesPerFrame
  }

  func decodeMono(into output: UnsafeMutablePointer<Float>) {
    for frame in 0..<Int(frameCount) {
      let offset = frame * strideBytes
      let first = sample(left, offset)
      if let right {
        output[frame] = (first + sample(right, offset + rightOffset)) * 0.5
      } else {
        output[frame] = first
      }
    }
  }

  private func sample(_ bytes: UnsafeRawBufferPointer, _ offset: Int) -> Float {
    let bigEndian = flags & kAudioFormatFlagIsBigEndian != 0
    if bits == 16 {
      let raw = bytes.loadUnaligned(fromByteOffset: offset, as: Int16.self)
      return Float(bigEndian ? Int16(bigEndian: raw) : Int16(littleEndian: raw)) / 32768
    }
    if sampleBytes == 3 {
      let low = UInt32(bytes[offset + (bigEndian ? 2 : 0)])
      let mid = UInt32(bytes[offset + 1])
      let high = UInt32(bytes[offset + (bigEndian ? 0 : 2)])
      let signed = Int32(bitPattern: (high << 24) | (mid << 16) | (low << 8))
      return Float(signed) / 2_147_483_648
    }
    let raw = bytes.loadUnaligned(fromByteOffset: offset, as: UInt32.self)
    let word = bigEndian ? UInt32(bigEndian: raw) : UInt32(littleEndian: raw)
    if flags & kAudioFormatFlagIsFloat != 0 { return Float(bitPattern: word) }
    // Put the sign bit at bit 31, discarding padding on either side.
    if bits == 24 {
      let aligned = flags & kAudioFormatFlagIsAlignedHigh != 0 ? word & 0xFFFF_FF00 : word << 8
      return Float(Int32(bitPattern: aligned)) / 2_147_483_648
    }
    return Float(Int32(bitPattern: word)) / 2_147_483_648
  }
}
