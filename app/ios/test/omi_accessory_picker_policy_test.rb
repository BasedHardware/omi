# frozen_string_literal: true

require 'minitest/autorun'
require 'open3'
require 'tmpdir'

# Apple's accessory picker and a live CBCentralManager (omi#27486): when the central must step
# aside for the sheet, when it must stay, and which of iOS's two 550 refusals an error is.
class OmiAccessoryPickerPolicyTest < Minitest::Test
  IOS_ROOT = File.expand_path('..', __dir__)
  POLICY_SOURCE = File.join(IOS_ROOT, 'Runner', 'Ble', 'OmiBlePairingPolicy.swift')
  MANAGER_SOURCE = File.join(IOS_ROOT, 'Runner', 'Ble', 'OmiBleManager.swift')
  PLUGIN_SOURCE = File.join(IOS_ROOT, 'Runner', 'Ble', 'OmiAccessorySetupPlugin.swift')

  def test_policy
    Dir.mktmpdir('omi-accessory-picker-policy') do |directory|
      harness = File.join(directory, 'main.swift')
      binary = File.join(directory, 'omi-accessory-picker-policy-test')
      File.write(harness, <<~SWIFT)
        import CoreBluetooth
        import Foundation

        @main
        struct OmiAccessoryPickerPolicyTestHarness {
            static func central(
                exists: Bool = true, alreadyReleased: Bool = false,
                authorization: CBManagerAuthorization = .allowedAlways,
                connected: Int = 0, inUse: Bool = false
            ) -> OmiAccessoryPickerPolicy.Central {
                OmiAccessoryPickerPolicy.central(
                    exists: exists, alreadyReleased: alreadyReleased, authorization: authorization,
                    connected: connected, inUse: inUse
                )
            }

            static func refused(_ message: String) -> NSError {
                // The userInfo AccessorySetupKit builds (read from a simulator run, iOS 27.2).
                NSError(domain: "ASErrorDomain", code: 550, userInfo: [
                    NSDebugDescriptionErrorKey: message,
                    NSLocalizedFailureReasonErrorKey: message,
                    "cuErrorMsg": message,
                ])
            }

            static func main() {
                // The old app-wide permission answered and nothing using the central: it steps aside.
                precondition(central() == .released)
                precondition(central(authorization: .denied) == .released)
                precondition(central(authorization: .restricted) == .released)
                // Never answered: iOS does not refuse the sheet over the central, so it stays.
                precondition(central(authorization: .notDetermined) == .kept)
                precondition(central(authorization: .notDetermined, connected: 1) == .kept)
                // A connected device, a user scan, a probe or a queued connect keeps the central. A saved
                // pendant only waiting to reconnect is not an input: it pauses for the sheet (SCA-6563).
                precondition(central(connected: 1) == .busy)
                precondition(central(inUse: true) == .busy)
                // Not created yet, or already released by this pick.
                precondition(central(exists: false) == .none)
                precondition(central(exists: false, alreadyReleased: true) == .released)
                precondition(central(exists: false, authorization: .notDetermined) == .none)

                precondition(OmiAccessoryPickerPolicy.centralBlocksPicker(authorization: .allowedAlways))
                precondition(OmiAccessoryPickerPolicy.centralBlocksPicker(authorization: .denied))
                precondition(!OmiAccessoryPickerPolicy.centralBlocksPicker(authorization: .notDetermined))

                precondition(OmiAccessoryPickerPolicy.refusal(
                    refused("CBManagers active with global permissions")) == "central_alive")
                precondition(OmiAccessoryPickerPolicy.refusal(
                    refused("Application is not in foreground.")) == "not_active")
                precondition(OmiAccessoryPickerPolicy.refusal(refused("Something new")) == "other")
                precondition(OmiAccessoryPickerPolicy.refusal(
                    NSError(domain: "ASErrorDomain", code: 550, userInfo: nil)) == "other")
                precondition(OmiAccessoryPickerPolicy.refusal(
                    NSError(domain: "ASErrorDomain", code: 500, userInfo: nil)) == nil)
                precondition(OmiAccessoryPickerPolicy.refusal(
                    NSError(domain: "CBErrorDomain", code: 550, userInfo: nil)) == nil)

                precondition(OmiAccessoryPickerPolicy.name(.notDetermined) == "not_determined")
                precondition(OmiAccessoryPickerPolicy.name(.allowedAlways) == "allowed")
                precondition(OmiAccessoryPickerPolicy.name(.denied) == "denied")
                precondition(OmiAccessoryPickerPolicy.name(.restricted) == "restricted")

                // Migration (SCA-6563): only a sheet the person saw, or one that never reported back,
                // counts toward the cap; a refused or failed sheet never does; migrating resets it.
                typealias Migration = OmiAccessoryMigrationPolicy
                precondition(Migration.declines(after: 0, presented: false, timedOut: false, remaining: 1) == 0)
                precondition(Migration.declines(after: 2, presented: false, timedOut: false, remaining: 1) == 2)
                precondition(Migration.declines(after: 0, presented: true, timedOut: false, remaining: 1) == 1)
                precondition(Migration.declines(after: 1, presented: false, timedOut: true, remaining: 2) == 2)
                precondition(Migration.declines(after: 2, presented: true, timedOut: false, remaining: 0) == 0)
                precondition(Migration.shouldAsk(declines: 2) && !Migration.shouldAsk(declines: 3))
            }
        }
      SWIFT

      stdout, stderr, compile_status = Open3.capture3(
        'swiftc', '-parse-as-library', POLICY_SOURCE, harness, '-o', binary
      )
      assert compile_status.success?, "compile failed: #{stderr}\n#{stdout}"

      stdout, stderr, run_status = Open3.capture3(binary)
      assert run_status.success?, "run failed: #{stderr}\n#{stdout}"
    end
  end

  # The manager counts every use of the central before it releases it, and the picker gives it back
  # on every way a pick ends.
  def test_wiring
    manager = File.read(MANAGER_SOURCE)
    release = manager[/func releaseCentralForPicker\(\).*?\n    }\n/m]
    refute_nil release, 'releaseCentralForPicker is missing'
    %w[.connected headlessRetiringLinks deferredConnects isScanning pendingScan presenceProbe
       CBManager.authorization].each do |input|
      assert_includes release, input, "the release decision no longer reads #{input}"
    end
    assert_match(/if decision == \.released, let central = centralManager \{.*?peripherals\.removeAll\(\)\s+central\.delegate = nil\s+centralManager = nil/m,
                 release)
    refute_includes release, 'savedReconnect.count +', 'a saved pendant waiting to reconnect must not keep the central (SCA-6563)'

    restore = manager[/func restoreCentralAfterPicker\(.*?\n    }\n/m]
    assert_includes restore, 'createCentralManager()'
    state = manager[/func centralManagerDidUpdateState\(.*?\n    }\n/m]
    assert_includes state, 'finishPickerRestore()', 'a restored central must release the waiting pick result'

    plugin = File.read(PLUGIN_SOURCE)
    pick = plugin[/func pick\(preferKnownExcluding exclude: \[String\]\?, completion: @escaping \(\[String: Any\]\) -> Void\) \{\n        OmiAccessorySession\.trace.*?\n    }\n/m]
    refute_nil pick
    assert_operator pick.index('OmiBleManager.shared.releaseCentralForPicker()'), :<,
                    pick.index('showPicker(items, generation: pickGeneration, retried: false)'),
                    'the central must be released before the sheet is asked for'
    finish = plugin[/private func finishOperation\(error: Error\?\) \{.*?\n    }\n/m]
    assert_includes finish, 'OmiBleManager.shared.restoreCentralAfterPicker { report(result) }'
    refute_match(/\breport\(\[/, finish, 'every pick result must pass through the central restore')
    # Past the stale branch a central may be released with no pick left to end: every answer `pick`
    # gives from there on goes through the restore.
    after_stale = pick[pick.index('previous(["outcome": "cancelled", "error": "stale"])')..]
    refute_match(/(?<!\{ )\bcompletion\(/, after_stale.sub('operation = .picking(completion)', ''),
                 'a pick answer after the stale branch skips the central restore')
  end

  # Migration counts declines, not attempts, under a key 1.0.603-1.0.605 never wrote (SCA-6563).
  def test_migration_decline_wiring
    plugin = File.read(PLUGIN_SOURCE)
    assert_includes plugin, 'private static let declinesKey = "omi_ask_migration_declines"'
    refute_match(/forKey: attemptsKey|"omi_ask_migration_attempts"\s*$/, plugin)
    show = plugin[/private func showMigration\(.*?\n    }\n/m]
    refute_includes show, 'setDeclines', 'a migration sheet that has not shown must not count'
    assert_includes show, 'migrationPresented = false'
    finish = plugin[/private func finishMigration\(reason: String(?:, error: Error\? = nil)?\) \{.*?\n    }\n/m]
    assert_includes finish, 'OmiAccessoryMigrationPolicy.declines('
    assert_includes finish, 'presented: presented'
    assert_includes finish, 'migrationPresented || reason == "picker_dismissed"'
    assert_match(/case \.pickerDidPresent:.*?if case \.migrating = operation \{ migrationPresented = true \}/m, plugin)
    reset = plugin[/    static func reset\(\) \{.*?\n    }\n/m] or raise 'missing OmiAccessoryMigrationStore.reset'
    assert_equal 1, plugin.sub(reset, '').scan('setDeclines(').length - 1,
                 'declines are written only when a migration ends (or reset on account deletion)'
  end

  # Account deletion (never Sign Out) gives every accessory back and clears the native pairing memory
  # a new account on this phone must not inherit.
  def test_remove_all_wiring
    plugin = File.read(PLUGIN_SOURCE)
    manager = File.read(MANAGER_SOURCE)
    assert_match(/case "removeAll":\s+session\.removeAll \{ result\(\$0\) \}/, plugin)
    reset = plugin[/    static func reset\(\) \{.*?\n    }\n/m]
    assert_includes reset, 'setKnown([])'
    assert_includes reset, 'setDeclines(0)'
    session_class = plugin[0...plugin.index('private final class OmiAccessorySessionCore')]
    session = session_class[/    func removeAll\(completion: @escaping \(\[String: Any\]\) -> Void\) \{.*?\n    }\n/m]
    refute_nil session, 'missing OmiAccessorySession.removeAll'
    assert_includes session, 'OmiAccessoryMigrationStore.reset()'
    assert_includes session, 'OmiBleManager.shared.clearAllSavedReconnects()'
    # Synchronous store clears precede async accessory removal so a late callback cannot wipe a new account.
    assert_operator session.index('OmiAccessoryMigrationStore.reset()'), :<, session.index('core.removeAll(completion: finish)')
    assert_operator session.index('OmiBleManager.shared.clearAllSavedReconnects()'), :<, session.index('core.removeAll(completion: finish)')
    # Stores clear on every iOS version, not only when AccessorySetupKit is there.
    assert_includes session, 'finish(["found": 0, "removed": 0, "failed": 0])'
    core = plugin[plugin.index('private final class OmiAccessorySessionCore')..]
    removal = core[/    func removeAll\(completion:.*?\n    }\n/m]
    assert_includes removal, 'session.removeAccessory(accessory)'
    assert_includes removal, 'group.notify(queue: .main)'
    clear = manager[/    func clearAllSavedReconnects\(\) -> Int \{.*?\n    }\n/m]
    refute_nil clear, 'missing OmiBleManager.clearAllSavedReconnects'
    assert_includes clear, 'configureSavedReconnect(uuid: uuid, enabled: false)'
    assert_includes clear, 'disconnectPeripheral(uuid: uuid)'
    assert_includes clear, 'reconnectIntent.clearAll()'
  end

  # The production catalog, run (omi#27313): a Limitless Pendant found by its name maps to `limitless`, a
  # find is classified from its advertisement when its descriptor is empty, and both Info plists declare
  # every descriptor.
  def test_catalog_and_discovery
    plugin = File.read(PLUGIN_SOURCE)
    start = plugin.index('enum OmiAccessoryCatalog {') or raise 'missing OmiAccessoryCatalog'
    catalog = plugin[start...(plugin.index("\n}\n", start) + 3)]
    # The host has neither AccessorySetupKit nor Flutter: drop the descriptor wrapper and the image lookup.
    catalog = catalog.sub(/^    #if canImport\(AccessorySetupKit\)\n.*?^    #endif\n/m, '')
                     .sub(/^    static func productImage\(.*?\n    }\n/m, '')
    refute_includes catalog, 'ASDiscoveryDescriptor'
    refute_includes catalog, 'UIImage'
    assert_includes catalog, 'static func entry(service: CBUUID?, company: UInt16, name: String?) -> Entry?'
    assert_match(/static func entry\(matching descriptor: ASDiscoveryDescriptor\) -> Entry\? \{\n\s+entry\(service: descriptor\.bluetoothServiceUUID, company: descriptor\.bluetoothCompanyIdentifier\.rawValue,\n\s+name: descriptor\.bluetoothNameSubstring\)/,
                 plugin, 'the descriptor wrapper must pass all three filters to the tested matcher')
    assert_includes plugin, 'if let name = entry.bluetoothName { descriptor.bluetoothNameSubstring = name }'
    assert_includes plugin, 'result["bluetoothName"] = name', 'Dart maps a picked accessory with its name'
    core = plugin[plugin.index('private final class OmiAccessorySessionCore')..]
    pick = core[/func pick\(preferKnownExcluding exclude: \[String\]\?.*?\n    }\n/m]
    assert_includes pick, 'OmiAccessoryCatalog.offered(filtering: filtering)'
    refute_includes pick, 'OmiAccessoryCatalog.entries.map', 'every pick goes through `offered`'
    discovered = plugin[/private func discovered\(_ accessory: ASDiscoveredAccessory\) \{.*?\n    }\n/m]
    refute_nil discovered
    assert_includes discovered, 'OmiAccessoryCatalog.entry(advertisedBy: accessory.bluetoothAdvertisementData)'
    assert_includes discovered, 'let key = id?.uuidString ?? "obj-\\(ObjectIdentifier(accessory).hashValue)"',
                    'iOS reports each accessory once: one row per accessory, not per descriptor'
    assert_includes discovered, 'pickDiscovery.record('
    Dir.mktmpdir('omi-accessory-catalog') do |directory|
      source = File.join(directory, 'catalog.swift')
      binary = File.join(directory, 'test')
      File.write(source, "import CoreBluetooth\nimport Foundation\n\n#{catalog}")
      harness = File.join(__dir__, 'omi_accessory_catalog_test.swift')
      stdout, stderr, compile = Open3.capture3('swiftc', '-parse-as-library', POLICY_SOURCE, source, harness, '-o', binary)
      assert compile.success?, "catalog harness compile failed:\n#{stdout}\n#{stderr}"
      plists = %w[Info.plist Info-Dev.plist].map { |name| File.join(IOS_ROOT, 'Runner', name) }
      stdout, stderr, run = Open3.capture3(binary, *plists)
      assert run.success?, "catalog assertions failed:\n#{stdout}\n#{stderr}"
    end
  end

  # The session's pick paths, run: production `pick`, `showPicker` and `finishOperation` against the
  # production release/restore of the central, with AccessorySetupKit, the clock and timers faked.
  def test_session_pick_paths
    plugin = File.read(PLUGIN_SOURCE)
    manager = File.read(MANAGER_SOURCE)
    extract = lambda do |source, signatures|
      signatures.map do |signature|
        start = source.index("    #{signature}")
        raise "missing production method #{signature}" unless start
        source[start...(source.index("\n    }", start) + "\n    }".length)]
      end.join("\n")
    end
    core = plugin[plugin.index('private final class OmiAccessorySessionCore')..]
    session = extract.call(core, [
      'func pick(preferKnownExcluding', 'private func showPicker(_ items', 'private func finishOperation(error',
      'private func diagnostics(stage', 'private static func errorCode(',
    ]).gsub('private ', '').gsub('Date()', 'SessionHarness.now')
      .gsub('CBManager.authorization', 'TestBluetooth.authorization')
    constants = %w[supersedeWindow pickerRestricted restrictedWait].map do |name|
      plugin[/^    private static let #{name}\b.*$/] or raise "missing production constant #{name}"
    end.join("\n").gsub('private ', '')
    central = extract.call(manager, [
      'func releaseCentralForPicker(', 'func restoreCentralAfterPicker(', 'private func finishPickerRestore(',
    ]).gsub('private ', '').gsub('CBManager.authorization', 'TestBluetooth.authorization')
      .gsub('DispatchQueue.main.asyncAfter(deadline: .now() + 2)',
            'TestQueue.shared.asyncAfter(deadline: TestQueue.shared.now + 2)')
    assert_includes central, 'TestQueue.shared.asyncAfter', 'the restore cap is no longer the timer this harness fakes'
    harness = File.read(File.join(__dir__, 'omi_accessory_picker_session_test.swift'))
      .sub('    // Production session constants are inserted here by the Ruby runner.', constants)
      .sub('    // Production pick paths are inserted here by the Ruby runner.', session)
      .sub('    // Production central release and restore are inserted here by the Ruby runner.', central)
    Dir.mktmpdir('omi-accessory-picker-session') do |directory|
      source = File.join(directory, 'harness.swift')
      binary = File.join(directory, 'test')
      File.write(source, harness)
      stdout, stderr, compile = Open3.capture3('swiftc', '-parse-as-library', POLICY_SOURCE, source, '-o', binary)
      assert compile.success?, "session harness compile failed:\n#{stdout}\n#{stderr}"
      stdout, stderr, run = Open3.capture3(binary)
      assert run.success?, "session pick path assertions failed:\n#{stdout}\n#{stderr}"
    end
  end
end
