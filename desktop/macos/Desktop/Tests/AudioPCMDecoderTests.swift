import CoreAudio
import XCTest

@testable import Omi_Computer

final class AudioPCMDecoderTests: XCTestCase {
  private func decode(
    _ bytes: [UInt8], bits: UInt32 = 16, flags: AudioFormatFlags = kAudioFormatFlagIsSignedInteger,
    channels: UInt32 = 1, width: UInt32? = nil, second: [UInt8]? = nil,
    rate: Double = 48000, id: AudioFormatID = kAudioFormatLinearPCM
  ) -> [Float]? {
    let bufferChannels = second == nil ? channels : 1
    var format = AudioStreamBasicDescription()
    format.mFormatID = id
    format.mSampleRate = rate
    format.mChannelsPerFrame = channels
    format.mBitsPerChannel = bits
    format.mFormatFlags = flags | (second == nil ? 0 : kAudioFormatFlagIsNonInterleaved)
    format.mBytesPerFrame = (width ?? bits / 8) * bufferChannels
    let list = AudioBufferList.allocate(maximumBuffers: second == nil ? 1 : 2)
    defer { free(list.unsafeMutablePointer) }
    return bytes.withUnsafeBytes { first in
      (second ?? []).withUnsafeBytes { other in
        list[0] = AudioBuffer(
          mNumberChannels: bufferChannels, mDataByteSize: UInt32(first.count),
          mData: UnsafeMutableRawPointer(mutating: first.baseAddress))
        if second != nil {
          list[1] = AudioBuffer(
            mNumberChannels: 1, mDataByteSize: UInt32(other.count),
            mData: UnsafeMutableRawPointer(mutating: other.baseAddress))
        }
        guard let decoder = AudioPCMDecoder(UnsafePointer(list.unsafeMutablePointer), format: format) else {
          return nil
        }
        var result = [Float](repeating: 0, count: Int(decoder.frameCount))
        decoder.decodeMono(into: &result)
        return result
      }
    }
  }

  func testSigned16AndStereoMix() {
    let samples: [UInt8] = [0xE8, 3, 0x18, 0xFC]
    XCTAssertEqual(decode(samples), [1000.0 / 32768, -1000.0 / 32768])
    XCTAssertEqual(decode(samples, channels: 2), [0])
    XCTAssertEqual(decode([0x40, 0], flags: kAudioFormatFlagIsSignedInteger | kAudioFormatFlagIsBigEndian), [0.5])
  }

  func testFloatAndPlanarStereo() {
    let samples: [UInt8] = [0, 0, 0, 0x3F, 0, 0, 0, 0xBF]
    XCTAssertEqual(decode(samples, bits: 32, flags: kAudioFormatFlagIsFloat), [0.5, -0.5])
    XCTAssertEqual(
      decode(samples, bits: 32, flags: kAudioFormatFlagIsFloat, channels: 2, second: [UInt8](repeating: 0, count: 8)),
      [0.25, -0.25])
    XCTAssertNil(decode(samples, bits: 32, flags: kAudioFormatFlagIsFloat, channels: 2, second: [0]))
  }

  func testSigned24SignExtensionAndPadding() {
    let signed = kAudioFormatFlagIsSignedInteger
    let expected: [Float] = [-1, -1.0 / 8_388_608]
    XCTAssertEqual(decode([0, 0, 128, 255, 255, 255], bits: 24, flags: signed | kAudioFormatFlagIsPacked), expected)
    XCTAssertEqual(decode([0, 0, 128, 255, 255, 255, 255, 255], bits: 24, width: 4), expected)
    XCTAssertEqual(
      decode([255, 0, 0, 128, 0, 255, 255, 255], bits: 24, flags: signed | kAudioFormatFlagIsAlignedHigh, width: 4),
      expected)
    XCTAssertEqual(decode([128, 0, 0, 255, 255, 255], bits: 24, flags: signed | kAudioFormatFlagIsBigEndian), expected)
  }

  func testSigned32() {
    XCTAssertEqual(decode([0, 0, 0, 128, 0, 0, 0, 64], bits: 32), [-1, 0.5])
  }

  func testInvalidInput() {
    XCTAssertNil(decode([0, 0], id: kAudioFormatMPEG4AAC))
    XCTAssertNil(decode([0, 0], rate: 0))
    XCTAssertNil(decode([0, 0], channels: 0))
    XCTAssertNil(decode([0, 0], width: 0))
    XCTAssertNil(decode([0, 0], flags: 0))
    XCTAssertNil(decode([0, 0, 0]))
    XCTAssertNil(decode([]))
  }
}
