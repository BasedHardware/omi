import AppKit
import XCTest

@testable import Omi_Computer

/// Regression coverage for `RewindStorage.downsampledImage`.
///
/// Rewind search rows load a screenshot for a 120×80 view. They used to decode
/// the full-resolution image and retain it, so a long results list held many
/// full-size NSImages in memory. The rows now decode a bounded thumbnail via
/// this pure ImageIO helper.
final class RewindStorageDownsampleTests: XCTestCase {
  func testDownsampleBoundsTheLongestEdge() throws {
    let data = try makeJPEGData(width: 1000, height: 600)
    let thumb = try XCTUnwrap(RewindStorage.downsampledImage(from: data, maxPixelSize: 120))
    let cg = try XCTUnwrap(thumb.cgImage(forProposedRect: nil, context: nil, hints: nil))
    XCTAssertLessThanOrEqual(max(cg.width, cg.height), 120, "Longest edge must be capped at maxPixelSize")
    XCTAssertGreaterThan(min(cg.width, cg.height), 0)
  }

  func testDownsampleRejectsNonImageData() {
    XCTAssertNil(RewindStorage.downsampledImage(from: Data([0, 1, 2, 3]), maxPixelSize: 120))
  }

  func testDownsampleRejectsNonPositiveMaxSize() throws {
    let data = try makeJPEGData(width: 64, height: 64)
    XCTAssertNil(RewindStorage.downsampledImage(from: data, maxPixelSize: 0))
  }

  /// The frame cache's byte limit only holds if each entry costs its real bitmap size; a flat
  /// 4 MB estimate let ~20 MB Retina frames overrun the 100 MB limit several times over.
  func testFrameCacheCostIsTheDecodedBitmapSize() throws {
    let cg = try makeCGImage(width: 3024, height: 1964)
    XCTAssertEqual(RewindStorage.frameCacheCost(for: cg), cg.bytesPerRow * cg.height)
    XCTAssertGreaterThan(RewindStorage.frameCacheCost(for: cg), 4 * 1024 * 1024)
  }

  /// OCR JPEG bytes are encoded straight from the CGImage (no TIFF intermediate) and must still
  /// round-trip to an image of the same size.
  func testJPEGEncodeFromCGImageRoundTrips() throws {
    let cg = try makeCGImage(width: 320, height: 200)
    let jpeg = try XCTUnwrap(RewindStorage.jpegData(from: cg, quality: 1.0))
    XCTAssertEqual(Array(jpeg.prefix(2)), [0xFF, 0xD8], "must be JPEG, not TIFF")
    let source = try XCTUnwrap(CGImageSourceCreateWithData(jpeg as CFData, nil))
    let decoded = try XCTUnwrap(CGImageSourceCreateImageAtIndex(source, 0, nil))
    XCTAssertEqual(decoded.width, 320)
    XCTAssertEqual(decoded.height, 200)
  }

  private func makeCGImage(width: Int, height: Int) throws -> CGImage {
    let context = try XCTUnwrap(
      CGContext(
        data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0,
        space: CGColorSpaceCreateDeviceRGB(),
        bitmapInfo: CGImageAlphaInfo.premultipliedFirst.rawValue))
    context.setFillColor(CGColor(red: 0.2, green: 0.6, blue: 0.9, alpha: 1))
    context.fill(CGRect(x: 0, y: 0, width: width, height: height))
    return try XCTUnwrap(context.makeImage())
  }

  private func makeJPEGData(width: Int, height: Int) throws -> Data {
    let rep = try XCTUnwrap(
      NSBitmapImageRep(
        bitmapDataPlanes: nil, pixelsWide: width, pixelsHigh: height,
        bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true, isPlanar: false,
        colorSpaceName: .deviceRGB, bytesPerRow: 0, bitsPerPixel: 0))
    return try XCTUnwrap(rep.representation(using: .jpeg, properties: [:]))
  }
}
