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
                links: Int = 0, savedDevices: Int = 0, scanning: Bool = false
            ) -> OmiAccessoryPickerPolicy.Central {
                OmiAccessoryPickerPolicy.central(
                    exists: exists, alreadyReleased: alreadyReleased, authorization: authorization,
                    links: links, savedDevices: savedDevices, scanning: scanning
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
                precondition(central(authorization: .notDetermined, links: 1) == .kept)
                // A connected or connecting device, a saved device or a scan keeps the central.
                precondition(central(links: 1) == .busy)
                precondition(central(savedDevices: 1) == .busy)
                precondition(central(scanning: true) == .busy)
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
    %w[peripherals.count savedReconnect.count deferredConnects.count isScanning pendingScan presenceProbe
       savedScanTargets diagnosticScanTargets CBManager.authorization].each do |input|
      assert_includes release, input, "the release decision no longer reads #{input}"
    end
    assert_match(/if decision == \.released, let central = centralManager \{\s+central\.delegate = nil\s+centralManager = nil/,
                 release)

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
  end
end
