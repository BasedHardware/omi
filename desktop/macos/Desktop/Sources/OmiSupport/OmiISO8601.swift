import Foundation

/// Parses the ISO-8601 instants the backend sends, with or without fractional seconds.
///
/// `ISO8601DateFormatter` costs tens of microseconds per parse and far more to construct, and a
/// synced page carries thousands of dates. The two shapes the wire uses
/// (`2026-01-25T22:51:07.159249Z`, `2026-01-25T22:51:07+00:00`) are read directly here; every other
/// spelling still goes through the formatters, so what is accepted does not change. The value is the
/// formatter's to the last bit: it truncates fractions to milliseconds, and local caches compare these
/// dates with stored ones to decide which copy is newer.
public enum OmiISO8601 {
  private nonisolated(unsafe) static let fractional: ISO8601DateFormatter = {
    let formatter = ISO8601DateFormatter()
    formatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    return formatter
  }()
  private nonisolated(unsafe) static let standard = ISO8601DateFormatter()

  public static func date(from string: String) -> Date? {
    var string = string
    if let date = string.withUTF8(parseWireInstant) { return date }
    return formatterDate(from: string)
  }

  /// The formatter answer the fast path must agree with.
  static func formatterDate(from string: String) -> Date? {
    fractional.date(from: string) ?? standard.date(from: string)
  }

  static func parseWireInstant(_ bytes: UnsafeBufferPointer<UInt8>) -> Date? {
    guard bytes.count >= 20 else { return nil }

    func number(_ start: Int, _ length: Int) -> Int? {
      var value = 0
      for index in start..<(start + length) {
        let digit = Int(bytes[index]) - 48
        guard (0...9).contains(digit) else { return nil }
        value = value * 10 + digit
      }
      return value
    }

    guard bytes[4] == UInt8(ascii: "-"), bytes[7] == UInt8(ascii: "-"), bytes[10] == UInt8(ascii: "T"),
      bytes[13] == UInt8(ascii: ":"), bytes[16] == UInt8(ascii: ":"),
      let year = number(0, 4), let month = number(5, 2), let day = number(8, 2),
      let hour = number(11, 2), let minute = number(14, 2), let second = number(17, 2),
      (1900...9999).contains(year), (1...12).contains(month), hour < 24, minute < 60, second < 60
    else { return nil }
    let isLeap = (year % 4 == 0 && year % 100 != 0) || year % 400 == 0
    let monthLength = month == 2 ? (isLeap ? 29 : 28) : ([4, 6, 9, 11].contains(month) ? 30 : 31)
    guard (1...monthLength).contains(day) else { return nil }

    var index = 19
    var milliseconds = 0
    if bytes[index] == UInt8(ascii: ".") {
      index += 1
      let start = index
      var scale = 100
      while index < bytes.count, (48...57).contains(bytes[index]) {
        milliseconds += (Int(bytes[index]) - 48) * scale
        scale /= 10
        index += 1
      }
      // Longer fractions than the wire sends go to the formatter.
      guard (1...9).contains(index - start) else { return nil }
    }

    var offset = 0
    guard index < bytes.count else { return nil }
    switch bytes[index] {
    case UInt8(ascii: "Z"):
      guard index + 1 == bytes.count else { return nil }
    case UInt8(ascii: "+"), UInt8(ascii: "-"):
      guard index + 6 == bytes.count, bytes[index + 3] == UInt8(ascii: ":"),
        let hours = number(index + 1, 2), let minutes = number(index + 4, 2), hours < 15, minutes < 60
      else { return nil }
      offset = (hours * 3600 + minutes * 60) * (bytes[index] == UInt8(ascii: "-") ? -1 : 1)
    default:
      return nil
    }

    // Days since 1970-01-01 in the proleptic Gregorian calendar.
    let shiftedYear = month <= 2 ? year - 1 : year
    let era = shiftedYear / 400
    let yearOfEra = shiftedYear - era * 400
    let dayOfYear = (153 * (month + (month > 2 ? -3 : 9)) + 2) / 5 + day - 1
    let dayOfEra = yearOfEra * 365 + yearOfEra / 4 - yearOfEra / 100 + dayOfYear
    let days = era * 146_097 + dayOfEra - 719_468
    let seconds = days * 86_400 + hour * 3600 + minute * 60 + second - offset
    // The formatter's own arithmetic; adding the fraction to a reference-date value rounds differently.
    let since1970 = Double(seconds * 1000 + milliseconds) / 1000
    return Date(timeIntervalSinceReferenceDate: since1970 - Date.timeIntervalBetween1970AndReferenceDate)
  }
}
