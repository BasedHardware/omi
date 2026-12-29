import XCTest

@testable import Omi_Computer

final class SafariWindowPrivacyTests: XCTestCase {
  /// Every language in Safari 27.2: "%@, Private Browsing" and "Private Browsing (window title)".
  private let wording: [(language: String, page: String, empty: String)] = [
    ("ar", "\u{200F}%@، التصفح الخاص", "تصفح خاص"),
    ("ca", "%@, navegació privada", "Navegació privada"),
    ("cs", "%@, anonymní procházení", "Anonymní procházení"),
    ("da", "%@, privat browser", "Privat browser"),
    ("de", "%@, „Privates Surfen“", "Privates Surfen"),
    ("el", "%@, Ιδιωτική περιήγηση", "Ιδιωτική περιήγηση"),
    ("en", "%@, Private Browsing", "Private Browsing"),
    ("en_AU", "%@, Private Browsing", "Private Browsing"),
    ("en_CA", "%@, Private Browsing", "Private Browsing"),
    ("en_GB", "%@, Private Browsing", "Private Browsing"),
    ("en_IN", "%@, Private Browsing", "Private Browsing"),
    ("en_PH", "%@, Private Browsing", "Private Browsing"),
    ("es", "%@, navegación privada", "Navegación privada"),
    ("es_419", "%@ con navegación privada", "Navegación privada"),
    ("es_US", "%@ con navegación privada", "Navegación privada"),
    ("fi", "%@, yksityinen selaus", "Yksityinen selaus"),
    ("fr", "%@, navigation privée", "Navigation privée"),
    ("fr_CA", "%@, navigation privée", "Navigation privée"),
    ("he", "\u{200F}%@, בגלישה פרטית", "גלישה פרטית"),
    ("hi", "%@, गोपनीय ब्राउज़िंग", "गोपनीय ब्राउज़िंग"),
    ("hr", "%@, privatno pretraživanje", "Privatno pretraživanje"),
    ("hu", "%@, privát böngészés", "Privát böngészés"),
    ("id", "%@, Penelusuran Pribadi", "Penelusuran Pribadi"),
    ("it", "%@, navigazione privata", "Navigazione privata"),
    ("ja", "%@、プライベートブラウズ", "プライベートブラウズ"),
    ("ko", "%@, 개인정보 보호 브라우징", "개인정보 보호 브라우징"),
    ("ms", "%@, Pelayaran Peribadi", "Pelayaran Peribadi"),
    ("nl", "%@, privémodus", "Privémodus"),
    ("no", "%@, Privat nettlesing", "Privat nettlesing"),
    ("pl", "%@, przeglądanie prywatne", "Przeglądanie prywatne"),
    ("pt", "%@, Navegação Privada", "Navegação Privada"),
    ("pt_PT", "%@, navegação privada", "Navegação privada"),
    ("ro", "%@, navigare privată", "Navigare privată"),
    ("ru", "%@, частный доступ", "Частный доступ"),
    ("sk", "%@, anonymné prezeranie", "Anonymné prezeranie"),
    ("sl", "%@, zasebno brskanje", "Zasebno brskanje"),
    ("sv", "%@, privat surfning", "Privat surfning"),
    ("th", "ท่องเว็บแบบส่วนตัวเรื่อง%@", "ท่องเว็บแบบส่วนตัว"),
    ("tr", "%@, Özel Dolaşma", "Özel Dolaşma"),
    ("uk", "%@, приватний перегляд", "Приватний перегляд"),
    ("vi", "%@, Duyệt riêng tư", "Duyệt riêng tư"),
    ("zh_CN", "%@，无痕浏览", "无痕浏览"),
    ("zh_HK", "%@，「私密瀏覽」", "私密瀏覽"),
    ("zh_TW", "%@，私密瀏覽", "私密瀏覽"),
  ]

  private func isPrivate(_ title: String?, app: String = "Safari") -> Bool {
    ScreenTaskPrivacy.isPrivateWindow(app: app, title: title)
  }

  func testEverySafariLanguageIsRecognised() {
    XCTAssertEqual(wording.count, 44)
    for (language, format, empty) in wording {
      for page in ["Blue kettle", "Personal — Blue kettle", "localhost:8000", "How to use Private Browsing"] {
        XCTAssertTrue(isPrivate(format.replacingOccurrences(of: "%@", with: page)), "\(language): \(page)")
      }
      XCTAssertTrue(isPrivate(empty), "\(language): no page")
      XCTAssertTrue(isPrivate("Blue kettle (\(empty))"), "\(language): in brackets")
      XCTAssertFalse(isPrivate("\(empty): Blue kettle"), "\(language): a page about it is ordinary")
    }
  }

  func testOrdinaryPagesThatMentionPrivateAreCaptured() {
    for title in [
      "Blue kettle", "Personal — Blue kettle", "Personal — Private beaches of Greece", "Private equity - Private",
      "How to use Private Browsing", "Personal — How to use Private Browsing", "Private window ideas for a small room",
      "Incognito (film)", "Personal — Частный доступ и другие режимы", "Start Page",
    ] {
      XCTAssertFalse(isPrivate(title), title)
    }
  }

  func testSafariWithoutATitleIsNotCaptured() {
    XCTAssertTrue(isPrivate(nil))
    XCTAssertTrue(isPrivate(""))
    XCTAssertNil(ScreenTaskCaptureResolution.resolve(app: "Safari", title: nil, window: 42) { _, _ in nil })
    XCTAssertFalse(isPrivate(nil, app: "Notes"))
  }

  func testOnlyTheAccessibilityTitleCountsForSafari() {
    let page = "Blue kettle"
    let fromList = ScreenCaptureService.windowTitle(
      bundleID: "com.apple.Safari", accessibility: nil, windowList: page)
    XCTAssertNil(fromList)
    XCTAssertTrue(isPrivate(fromList))
    XCTAssertEqual(
      ScreenCaptureService.windowTitle(bundleID: "com.apple.Safari", accessibility: page, windowList: "other"), page)
    XCTAssertEqual(
      ScreenCaptureService.windowTitle(bundleID: "com.google.Chrome", accessibility: nil, windowList: page), page)
  }

  func testSafariIsRecognisedByItsLocalizedNames() {
    for app in ["Safari", "Safari浏览器", "سفاري"] {
      XCTAssertTrue(isPrivate("Blue kettle，无痕浏览", app: app), app)
      XCTAssertFalse(isPrivate("Blue kettle", app: app), app)
    }
  }
}
