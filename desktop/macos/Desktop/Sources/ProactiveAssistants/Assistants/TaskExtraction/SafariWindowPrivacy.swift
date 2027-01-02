import Foundation

/// Safari names a private window only in its Accessibility title: "<page>, Private Browsing".
/// The words come from Safari's own translations, the same on macOS 14, 15, 26 and 27.
enum SafariWindowPrivacy {
  static let bundleID = "com.apple.Safari"

  /// The name macOS shows for Safari. It is "Safari" in every other language.
  static let appNames: Set<String> = ["Safari", "Safari浏览器", "سفاري"]

  /// True only when the title proves an ordinary window. Without a title nothing is proved.
  static func isOrdinaryWindow(title: String?) -> Bool {
    // Right-to-left titles carry invisible direction marks, which can stand after the last word.
    let title = String((title ?? "").unicodeScalars.filter { !$0.properties.isBidiControl })
    guard !title.isEmpty else { return false }
    return !(privateEndings + lockedEndings).contains { title.hasSuffix($0) }
      && !title.hasPrefix(thaiPrivateOpening)
      && !(privateWords + lockedWords).contains { title == $0 || title.hasSuffix("(\($0))") }
      && !isWebInspector(title)
  }

  /// Compared with the end of the title, so a page that only mentions private browsing is ordinary.
  private static let privateEndings = [
    ", Private Browsing", "، التصفح الخاص", ", navegació privada", ", anonymní procházení", ", privat browser",
    ", „Privates Surfen“", ", Ιδιωτική περιήγηση", ", navegación privada", " con navegación privada",
    ", yksityinen selaus", ", navigation privée", ", בגלישה פרטית", ", गोपनीय ब्राउज़िंग", ", privatno pretraživanje",
    ", privát böngészés", ", Penelusuran Pribadi", ", navigazione privata", "、プライベートブラウズ",
    ", 개인정보 보호 브라우징", ", Pelayaran Peribadi", ", privémodus", ", Privat nettlesing",
    ", przeglądanie prywatne", ", Navegação Privada", ", navegação privada", ", navigare privată",
    ", частный доступ", ", anonymné prezeranie", ", zasebno brskanje", ", privat surfning", ", Özel Dolaşma",
    ", приватний перегляд", ", Duyệt riêng tư", "，无痕浏览", "，「私密瀏覽」", "，私密瀏覽",
  ]

  /// Thai puts the words before the page title.
  private static let thaiPrivateOpening = "ท่องเว็บแบบส่วนตัวเรื่อง"

  /// The words alone, for a private window with no page. They also cover "Start Page (Private Browsing)",
  /// a form seen in a live run in July 2026.
  private static let privateWords = [
    "Private Browsing", "تصفح خاص", "Navegació privada", "Anonymní procházení", "Privat browser",
    "Privates Surfen", "Ιδιωτική περιήγηση", "Navegación privada", "Yksityinen selaus", "Navigation privée",
    "גלישה פרטית", "गोपनीय ब्राउज़िंग", "Privatno pretraživanje", "Privát böngészés", "Penelusuran Pribadi",
    "Navigazione privata", "プライベートブラウズ", "개인정보 보호 브라우징", "Pelayaran Peribadi", "Privémodus",
    "Privat nettlesing", "Przeglądanie prywatne", "Navegação Privada", "Navegação privada", "Navigare privată",
    "Частный доступ", "Anonymné prezeranie", "Zasebno brskanje", "Privat surfning", "ท่องเว็บแบบส่วนตัว",
    "Özel Dolaşma", "Приватний перегляд", "Duyệt riêng tư", "无痕浏览", "私密瀏覽",
  ]

  /// "Private Browsing Is Locked", shown over a locked private window, and "Locked Private Browsing", the
  /// name of that setting. Safari 27 titles a locked window "Private Browsing, Private Browsing".
  private static let lockedWords = [
    "التصفح الخاص مقفل", "Navegació privada bloquejada", "Anonymní prohlížení je zamknuté", "Privat browser er låst",
    "„Privates Surfen“ ist gesperrt", "Η Ιδιωτική περιήγηση είναι κλειδωμένη", "Private Browsing Is Locked",
    "La navegación privada está bloqueada", "Navegación privada bloqueada", "Yksityinen selaus on lukittu",
    "La navigation privée est verrouillée", "Navigation privée verrouillée", "מצב ״גלישה פרטית״ נעול",
    "गोपनीय ब्राउज़िंग लॉक है", "Privatno je pretraživanje zaključano", "A Privát böngészés zárolva van",
    "Penelusuran Pribadi Dikunci", "La navigazione privata è bloccata", "プライベートブラウズはロックされています", "개인정보 보호 브라우징이 잠겨 있음",
    "Pelayaran Peribadi Dikunci", "De privémodus is vergrendeld", "Privat nettlesing er låst",
    "Przeglądanie prywatne jest zablokowane", "A Navegação Privada Está Bloqueada", "Navegação privada bloqueada",
    "Navigarea privată este blocată", "Частный доступ заблокирован", "Anonymné prezeranie je zamknuté",
    "Zasebno brskanje je zaklenjeno", "Privat surfning är låst", "การท่องเว็บแบบส่วนตัวถูกล็อคอยู่",
    "Özel Dolaşma Kilitli", "Приватний перегляд замкнено", "Duyệt riêng tư được khóa", "无痕浏览已锁定", "私密瀏覽已鎖定",
    "تصفح خاص مقفل", "Bloqueig de la navegació privada", "Zamknuté anonymní prohlížení", "Låst Privat browser",
    "Gesperrtes privates Surfen", "Κλειδωμένη Ιδιωτική περιήγηση", "Locked Private Browsing",
    "Bloqueo de la navegación privada", "Lukittu yksityinen selaus", "Verrouillage de la navigation privée",
    "נעילת מצב ״גלישה פרטית״", "लॉक की गई गोपनीय ब्राउज़िंग", "Zaključano privatno pretraživanje",
    "Zárolt privát böngészés", "Penelusuran Pribadi yang Dikunci", "Navigazione privata protetta", "ロックされたプライベートブラウズ",
    "잠금 상태의 개인정보 보호 브라우징", "Vergrendelde privémodus", "Låst privat nettlesing", "Zablokowane przeglądanie prywatne",
    "Bloqueio da Navegação Privada", "Navegação privada protegida", "Navigare privată blocată",
    "Частный доступ с\u{00A0}защитой", "Zamknuté anonymné prezeranie", "Zaklenjeno zasebno brskanje",
    "Låst Privat surfning", "ล็อคการท่องเว็บแบบส่วนตัว", "Kilitli Özel Dolaşma", "Замикання приватного перегляду",
    "锁定的无痕浏览", "鎖定的私密瀏覽", "鎖定私密瀏覽",
  ]

  /// A separate Web Inspector window is titled "Web Inspector — <address>" or "Web Inspector [2] — <address>",
  /// with no word on whether the page is private.
  private static func isWebInspector(_ title: String) -> Bool {
    inspectorNames.contains { name in
      guard title.hasPrefix(name), let next = title.dropFirst(name.count).first(where: { !$0.isWhitespace })
      else { return false }
      return "—–-:[".contains(next)
    }
  }

  private static let inspectorNames = [
    "Web Inspector", "مراقب الويب", "Inspector web", "Inspektor webu", "Info om web", "Webinformationen",
    "Επιθεωρητής Ιστού", "Verkkoinspektori", "Inspecteur web", "Inspecteur Web", "סוקר האינטרנט", "वेब इंस्पेक्टर",
    "Web inspektor", "Webvizsgáló", "Inspektur Web", "ウェブインスペクタ", "웹 인스펙터", "Pemeriksa Web",
    "Webinfovenster", "Nettinspektør", "Inspektor www", "Inspetor Web", "Inspetor web", "Веб-инспектор",
    "Webový inšpektor", "Preglednik spleta", "Webbgranskare", "ตัวตรวจสอบเว็บ", "Web Denetçisi", "Вебінспектор",
    "Trình kiểm tra web", "Trình kiểm tra Web", "网页检查器", "網頁檢閲器", "網頁檢閱器",
  ]

  private static let lockedEndings = lockedWords.flatMap { words in [", ", "، ", "、", "，"].map { $0 + words } }
}
