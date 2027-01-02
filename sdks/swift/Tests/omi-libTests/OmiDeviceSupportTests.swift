import XCTest
import CoreBluetooth
@testable import omi_lib

final class OmiDeviceSupportTests: XCTestCase {
  private let audioService = CBUUID(string: "19B10000-E8F2-537E-4F6C-D104768A1214")

  private func isOmi(_ name: String?, services: [CBUUID]? = nil) -> Bool {
    BluetoothScanner.isOmiDevice(
      name: name, advertisementData: services.map { [CBAdvertisementDataServiceUUIDsKey: $0] } ?? [:])
  }

  func testDeviceAdvertisingTheAudioServiceIsFoundUnderAnyName() {
    XCTAssertTrue(isOmi("Omi", services: [audioService]))
    XCTAssertTrue(isOmi("Kitchen pendant", services: [CBUUID(string: "180A"), audioService]))
  }

  func testTheAdvertisedNameIsUsedWhenTheDeviceNameIsNotKnownYet() {
    XCTAssertTrue(BluetoothScanner.isOmiDevice(
      name: nil,
      advertisementData: [CBAdvertisementDataLocalNameKey: "Omi", CBAdvertisementDataServiceUUIDsKey: [audioService]]))
  }

  func testKnownNamesAreStillFoundWithoutServices() {
    for name in ["Friend", "Friend DevKit 2", "Omi DevKit 2"] {
      XCTAssertTrue(isOmi(name), name)
    }
  }

  func testOtherDevicesAreIgnored() {
    XCTAssertFalse(isOmi("Headphones", services: [CBUUID(string: "180F")]))
    XCTAssertFalse(isOmi("Omi"))
    XCTAssertFalse(isOmi(nil, services: [audioService]))
  }

  func testOmiFrameCodecDecodesTwentyMillisecondPackets() throws {
    let codec = try XCTUnwrap(Friend.FriendCodec(rawValue: 21)).codec
    XCTAssertEqual(codec.sampleRate, 16000)
    let silence = Data([0xF8, 0xFF, 0xFE])
    XCTAssertEqual(try codec.decode(data: silence).count, 320 * MemoryLayout<Int16>.size)
  }
}
