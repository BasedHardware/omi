import Darwin
import Foundation

// Replaces itself with `codex app-server`, keeping this process's App Sandbox. Codex
// therefore sees only this helper's container: its login and history stay there, and
// it cannot read the user's files, the private coach database, or ~/.codex/auth.json.
// The caller passes the Codex executable; stdio stays connected for JSON-RPC.

let arguments = CommandLine.arguments
guard arguments.count == 2 else {
  FileHandle.standardError.write(Data("usage: OmiCoachShareHelper <codex executable>\n".utf8))
  exit(64)
}

// Refuse to run Codex with the user's full file access: a sandboxed process's home
// is its container.
let container = NSHomeDirectory()
guard container.contains("/Library/Containers/") else {
  FileHandle.standardError.write(Data("share helper must run inside its App Sandbox\n".utf8))
  exit(78)
}

let codexHome = container + "/codex-home"
let workspace = container + "/empty-workspace"
for directory in [codexHome, workspace] {
  try? FileManager.default.createDirectory(
    atPath: directory, withIntermediateDirectories: true, attributes: [.posixPermissions: 0o700])
}
guard chdir(workspace) == 0 else { exit(73) }

let codex = arguments[1]
let environment = [
  "HOME=\(container)",
  "CODEX_HOME=\(codexHome)",
  "TMPDIR=\(NSTemporaryDirectory())",
  "PATH=/usr/bin:/bin",
  "LANG=en_US.UTF-8",
]
let argv = [codex, "app-server", "-c", "cli_auth_credentials_store=\"file\""]

var cArguments = argv.map { strdup($0) } + [nil]
var cEnvironment = environment.map { strdup($0) } + [nil]
execve(codex, &cArguments, &cEnvironment)
FileHandle.standardError.write(Data("could not start Codex (errno \(errno))\n".utf8))
exit(69)
