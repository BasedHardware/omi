import Foundation

/// Safari names a private window only in its Accessibility title: "<page>, Private Browsing".
/// The words come from Safari's own translations, the same on macOS 14, 15, 26 and 27.
enum SafariWindowPrivacy {
  static let bundleID = "com.apple.Safari"

  /// The name macOS shows for Safari. It is "Safari" in every other language.
  static let appNames: Set<String> = ["Safari", "Safari浏览器", "سفاري"]

  /// True only when the title proves an ordinary window. Without a title nothing is proved.
  static func isOrdinaryWindow(title: String?) -> Bool {
    guard let title, !title.isEmpty else { return false }
    return !privateEndings.contains { title.hasSuffix($0) }
      && !title.hasPrefix(thaiPrivateOpening)
      && !privateWords.contains { title == $0 || title.hasSuffix("(\($0))") }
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
}
