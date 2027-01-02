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

  /// Every language again: "Private Browsing Is Locked" and "Locked Private Browsing".
  private let lockedWording: [(language: String, banner: String, setting: String)] = [
    ("ar", "التصفح الخاص مقفل", "تصفح خاص مقفل"),
    ("ca", "Navegació privada bloquejada", "Bloqueig de la navegació privada"),
    ("cs", "Anonymní prohlížení je zamknuté", "Zamknuté anonymní prohlížení"),
    ("da", "Privat browser er låst", "Låst Privat browser"),
    ("de", "„Privates Surfen“ ist gesperrt", "Gesperrtes privates Surfen"),
    ("el", "Η Ιδιωτική περιήγηση είναι κλειδωμένη", "Κλειδωμένη Ιδιωτική περιήγηση"),
    ("en", "Private Browsing Is Locked", "Locked Private Browsing"),
    ("en_AU", "Private Browsing Is Locked", "Locked Private Browsing"),
    ("en_CA", "Private Browsing Is Locked", "Locked Private Browsing"),
    ("en_GB", "Private Browsing Is Locked", "Locked Private Browsing"),
    ("en_IN", "Private Browsing Is Locked", "Locked Private Browsing"),
    ("en_PH", "Private Browsing Is Locked", "Locked Private Browsing"),
    ("es", "La navegación privada está bloqueada", "Bloqueo de la navegación privada"),
    ("es_419", "Navegación privada bloqueada", "Bloqueo de la navegación privada"),
    ("es_US", "Navegación privada bloqueada", "Navegación privada bloqueada"),
    ("fi", "Yksityinen selaus on lukittu", "Lukittu yksityinen selaus"),
    ("fr", "La navigation privée est verrouillée", "Verrouillage de la navigation privée"),
    ("fr_CA", "Navigation privée verrouillée", "Navigation privée verrouillée"),
    ("he", "מצב ״גלישה פרטית״ נעול", "נעילת מצב ״גלישה פרטית״"),
    ("hi", "गोपनीय ब्राउज़िंग लॉक है", "लॉक की गई गोपनीय ब्राउज़िंग"),
    ("hr", "Privatno je pretraživanje zaključano", "Zaključano privatno pretraživanje"),
    ("hu", "A Privát böngészés zárolva van", "Zárolt privát böngészés"),
    ("id", "Penelusuran Pribadi Dikunci", "Penelusuran Pribadi yang Dikunci"),
    ("it", "La navigazione privata è bloccata", "Navigazione privata protetta"),
    ("ja", "プライベートブラウズはロックされています", "ロックされたプライベートブラウズ"),
    ("ko", "개인정보 보호 브라우징이 잠겨 있음", "잠금 상태의 개인정보 보호 브라우징"),
    ("ms", "Pelayaran Peribadi Dikunci", "Pelayaran Peribadi Dikunci"),
    ("nl", "De privémodus is vergrendeld", "Vergrendelde privémodus"),
    ("no", "Privat nettlesing er låst", "Låst privat nettlesing"),
    ("pl", "Przeglądanie prywatne jest zablokowane", "Zablokowane przeglądanie prywatne"),
    ("pt", "A Navegação Privada Está Bloqueada", "Bloqueio da Navegação Privada"),
    ("pt_PT", "Navegação privada bloqueada", "Navegação privada protegida"),
    ("ro", "Navigarea privată este blocată", "Navigare privată blocată"),
    ("ru", "Частный доступ заблокирован", "Частный доступ с\u{00A0}защитой"),
    ("sk", "Anonymné prezeranie je zamknuté", "Zamknuté anonymné prezeranie"),
    ("sl", "Zasebno brskanje je zaklenjeno", "Zaklenjeno zasebno brskanje"),
    ("sv", "Privat surfning är låst", "Låst Privat surfning"),
    ("th", "การท่องเว็บแบบส่วนตัวถูกล็อคอยู่", "ล็อคการท่องเว็บแบบส่วนตัว"),
    ("tr", "Özel Dolaşma Kilitli", "Kilitli Özel Dolaşma"),
    ("uk", "Приватний перегляд замкнено", "Замикання приватного перегляду"),
    ("vi", "Duyệt riêng tư được khóa", "Duyệt riêng tư được khóa"),
    ("zh_CN", "无痕浏览已锁定", "锁定的无痕浏览"),
    ("zh_HK", "私密瀏覽已鎖定", "鎖定的私密瀏覽"),
    ("zh_TW", "私密瀏覽已鎖定", "鎖定私密瀏覽"),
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

  func testALockedPrivateWindowIsPrivateInEveryLanguage() {
    XCTAssertEqual(lockedWording.count, 44)
    for (language, banner, setting) in lockedWording {
      for words in [banner, setting] {
        for title in [words, "Blue kettle, \(words)", "Blue kettle、\(words)", "Blue kettle (\(words))"] {
          XCTAssertTrue(isPrivate(title), "\(language): \(title)")
        }
        XCTAssertFalse(isPrivate("\(words): Blue kettle"), "\(language): a page about it is ordinary")
      }
    }
    // What Safari 27 calls a locked window: the words for an empty page, inside the usual form.
    for (language, format, empty) in wording {
      XCTAssertTrue(isPrivate(format.replacingOccurrences(of: "%@", with: empty)), language)
    }
  }

  /// The two forms WebKit uses for a Web Inspector in its own window, in every language where they differ.
  func testASeparateWebInspectorWindowIsNotCaptured() {
    for title in [
      "Web Inspector — %@", "Web Inspector [2] — %@", "مراقب الويب - %@", "مراقب الويب \u{200F}[2]— \u{200F}%@",
      "Inspector web: %@", "Inspector web [2]: %@", "Inspector web [2] — %@", "Inspektor webu – %@",
      "Inspektor webu [2] – %@", "Info om web — %@", "Info om web [2] – %@", "Webinformationen - %@",
      "Webinformationen [2] — %@", "Επιθεωρητής Ιστού — %@", "Verkkoinspektori — %@", "Inspecteur web — %@",
      "Inspecteur Web\u{00A0}– %@", "סוקר האינטרנט — %@", "वेब इंस्पेक्टर — %@", "Web inspektor — %@", "Webvizsgáló — %@",
      "Inspector web - %@", "Inspektur Web — %@", "ウェブインスペクタ — %@", "ウェブインスペクタ[2] — %@", "웹 인스펙터 — %@",
      "웹 인스펙터[2] — %@", "Pemeriksa Web — %@", "Webinfovenster — %@", "Nettinspektør – %@", "Inspektor www — %@",
      "Inspetor Web — %@", "Inspetor web — %@", "Inspetor web — [2] — %@", "Inspector web — %@",
      "Веб-инспектор\u{00A0}— %@", "Веб-инспектор [2]\u{00A0}— %@", "Webový inšpektor — %@", "Preglednik spleta – %@",
      "Webbgranskare – %@", "ตัวตรวจสอบเว็บ — %@", "Web Denetçisi - %@", "Вебінспектор — %@", "Trình kiểm tra web — %@",
      "Trình kiểm tra Web [2] — %@", "网页检查器 — %@", "網頁檢閲器 — %@", "網頁檢閱器 — %@",
    ] {
      XCTAssertTrue(isPrivate(title.replacingOccurrences(of: "%@", with: "localhost")), title)
    }
    XCTAssertFalse(isPrivate("Web Inspector tips"))
    XCTAssertFalse(isPrivate("How to open Web Inspector — a guide"))
  }

  func testInvisibleDirectionMarksDoNotHideAPrivateWindow() {
    for mark in ["\u{200E}", "\u{200F}", "\u{061C}", "\u{202C}", "\u{2069}", "\u{200F}\u{202C}"] {
      for (language, format, empty) in wording {
        let title = format.replacingOccurrences(of: "%@", with: "Blue kettle")
        XCTAssertTrue(isPrivate(title + mark), language)
        XCTAssertTrue(isPrivate(mark + title), language)
        XCTAssertTrue(isPrivate(empty + mark), language)
      }
      XCTAssertTrue(isPrivate("Blue kettle, Locked Private Browsing" + mark))
      XCTAssertTrue(isPrivate(mark), "nothing but a mark proves nothing")
      XCTAssertFalse(isPrivate("Blue kettle" + mark))
    }
  }

  /// `captureFrame` takes a preview or a full picture only when this decision allows one.
  func testTheCaptureDecisionSkipsPrivateWindows() {
    let start = Date(timeIntervalSinceReferenceDate: 5_000)
    let windows = [("Safari", "Blue kettle, Private Browsing"), ("Google Chrome", "Blue kettle (Incognito)")]
    for (app, privateTitle) in windows {
      var trigger = ProactiveCaptureTrigger(idleThreshold: 60, heartbeatInterval: 3)
      func decide(_ title: String, after seconds: TimeInterval, heartbeat: Bool = false)
        -> ProactiveCaptureTrigger.Decision
      {
        trigger.nextDecision(
          app: app, windowTitle: title, idleSeconds: 0, now: start.addingTimeInterval(seconds),
          forceHeartbeatCapture: heartbeat)
      }
      XCTAssertEqual(decide(privateTitle, after: 0), .skip, app)
      XCTAssertEqual(decide("Blue kettle", after: 1), .capture, app)
      XCTAssertEqual(decide(privateTitle, after: 10), .skip, app)
      XCTAssertEqual(decide(privateTitle, after: 20, heartbeat: true), .skip, app)
      XCTAssertEqual(decide("Blue kettle", after: 30), .preview, app)
    }
  }

  @MainActor
  func testTheSuggestionProbeTakesNoPictureOfAPrivateWindow() async {
    let saved = RewindSettings.shared.excludedApps
    defer { RewindSettings.shared.excludedApps = saved }
    RewindSettings.shared.excludedApps = []

    let windows: [(title: String?, isPictured: Bool)] = [
      ("Blue kettle, Private Browsing", false), (nil, false), ("Blue kettle", true),
    ]
    for (title, isPictured) in windows {
      var pictures = 0
      let frame = await ProactiveAssistantsPlugin.captureActiveWindowRespectingExclusions(
        appOverride: nil, windowTitleOverride: nil,
        activeWindow: { ("Safari", title, 42) },
        takePicture: { _ in
          pictures += 1
          return Data([1])
        })
      XCTAssertEqual(pictures, isPictured ? 1 : 0, title ?? "no title")
      XCTAssertEqual(frame?.windowTitle, isPictured ? title : nil)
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
