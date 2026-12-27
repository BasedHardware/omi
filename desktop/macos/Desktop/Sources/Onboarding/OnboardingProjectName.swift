import Foundation
import UniformTypeIdentifiers

/// The project that an indexed file belongs to. Setup saves these names to the person's account,
/// so only a folder may give one, never a document and never the person's own name.
enum OnboardingProjectName {
  /// The folder that holds a build file such as `package.json`.
  static func ofBuildFile(_ path: String) -> String? {
    name(ofFolder: ((path as NSString).deletingLastPathComponent as NSString).lastPathComponent)
  }

  /// The folder directly inside Projects or Documents. A file that lies there itself has none.
  static func ofFile(at path: String, in folder: String) -> String? {
    guard folder == "Projects" || folder == "Documents" else { return nil }
    let components = belowHome(path).split(separator: "/").map(String.init)
    guard let root = components.firstIndex(where: { isSame($0, folder) }), root + 2 < components.count
    else { return nil }
    return name(ofFolder: components[root + 1])
  }

  /// Nil for a folder that says where files are kept, not what they are about.
  private static func name(ofFolder folder: String) -> String? {
    let trimmed = folder.trimmingCharacters(in: .whitespacesAndNewlines)
    let home = FileManager.default.homeDirectoryForCurrentUser.lastPathComponent
    let excluded = [
      "", "/", "~", "Users", "Documents", "Projects", "Downloads", "Desktop", "Library", NSUserName(), NSFullUserName(),
      home,
    ]
    return isDocument(trimmed) || excluded.contains(where: { isSame($0, trimmed) }) ? nil : trimmed
  }

  /// Many documents are folders that macOS shows as one file, such as "Letter.rtfd".
  private static func isDocument(_ folder: String) -> Bool {
    UTType(filenameExtension: (folder as NSString).pathExtension, conformingTo: .directory)?
      .conforms(to: .package) ?? false
  }

  private static func isSame(_ one: String, _ other: String) -> Bool {
    one.caseInsensitiveCompare(other) == .orderedSame
  }

  private static func belowHome(_ path: String) -> String {
    let home = FileManager.default.homeDirectoryForCurrentUser.path + "/"
    return path.hasPrefix(home) ? String(path.dropFirst(home.count)) : path
  }
}
