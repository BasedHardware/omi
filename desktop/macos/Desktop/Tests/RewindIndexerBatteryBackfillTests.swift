import AppKit
import XCTest

@testable import Omi_Computer

final class RewindIndexerBatteryBackfillTests: XCTestCase {
  private actor CallRecorder {
    private(set) var clears = 0
    private(set) var recognizes = 0
    private(set) var saves = 0

    func clear() { clears += 1 }
    func recognize() { recognizes += 1 }
    func save() { saves += 1 }
  }

  private static let ocrResult = OCRResult(fullText: "hello", blocks: [], processedAt: Date())

  func testUndecodableImageClearsSkippedFlagWithoutOCR() async {
    let recorder = CallRecorder()

    let outcome = await RewindIndexer.backfillBatterySkippedRow(
      id: 7,
      loadImageData: { Data("not an image".utf8) },
      recognize: { _ in
        await recorder.recognize()
        return Self.ocrResult
      },
      save: { _ in await recorder.save() },
      clearSkipped: { await recorder.clear() }
    )

    XCTAssertEqual(outcome, .cleared)
    let clears = await recorder.clears
    let recognizes = await recorder.recognizes
    let saves = await recorder.saves
    XCTAssertEqual(clears, 1)
    XCTAssertEqual(recognizes, 0)
    XCTAssertEqual(saves, 0)
  }

  func testDecodableImageIsIndexedWithoutClearing() async throws {
    let png = try XCTUnwrap(Self.onePixelPNG())
    let recorder = CallRecorder()

    let outcome = await RewindIndexer.backfillBatterySkippedRow(
      id: 8,
      loadImageData: { png },
      recognize: { _ in
        await recorder.recognize()
        return Self.ocrResult
      },
      save: { _ in await recorder.save() },
      clearSkipped: { await recorder.clear() }
    )

    XCTAssertEqual(outcome, .indexed)
    let clears = await recorder.clears
    let recognizes = await recorder.recognizes
    let saves = await recorder.saves
    XCTAssertEqual(clears, 0)
    XCTAssertEqual(recognizes, 1)
    XCTAssertEqual(saves, 1)
  }

  func testMissingScreenshotClearsSkippedFlag() async {
    let recorder = CallRecorder()

    let outcome = await RewindIndexer.backfillBatterySkippedRow(
      id: 9,
      loadImageData: { throw RewindError.screenshotNotFound },
      recognize: { _ in Self.ocrResult },
      save: { _ in },
      clearSkipped: { await recorder.clear() }
    )

    XCTAssertEqual(outcome, .cleared)
    let clears = await recorder.clears
    XCTAssertEqual(clears, 1)
  }

  private static func onePixelPNG() -> Data? {
    guard
      let rep = NSBitmapImageRep(
        bitmapDataPlanes: nil, pixelsWide: 1, pixelsHigh: 1, bitsPerSample: 8,
        samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
        bytesPerRow: 0, bitsPerPixel: 0)
    else { return nil }
    return rep.representation(using: .png, properties: [:])
  }
}
