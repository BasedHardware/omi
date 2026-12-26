# frozen_string_literal: true

require 'minitest/autorun'
require 'open3'
require 'tmpdir'
class OmiBleConnectionPolicyTest < Minitest::Test
  IOS_ROOT = File.expand_path('..', __dir__)
  POLICY_SOURCE = File.join(IOS_ROOT, 'Runner', 'Ble', 'OmiBleConnectionPolicy.swift')

  def test_native_launch_registers_the_restorable_central_before_flutter_scene_setup
    delegate = File.read(File.join(IOS_ROOT, 'Runner/AppDelegate.swift'))
    launch = delegate[/didFinishLaunchingWithOptions launchOptions:.*?^  }/m]
    refute_nil launch
    assert_match(
      /if OmiBluetoothLaunchDiagnostics\.enabled \{\s+let restoreIDs = [^\n]+\s+if restoreIDs\.contains\(OmiBleManager\.restoreIdentifier\) \|\|\s+!OmiSavedReconnectIntent\(\)\.saved\.isEmpty \{\s+_ = OmiBleManager\.shared\s+\}\s+\}/,
      launch,
    )
    assert_operator launch.index('_ = OmiBleManager.shared'), :<, launch.index('super.application(')

    manager = File.read(File.join(IOS_ROOT, 'Runner/Ble/OmiBleManager.swift'))
    assert_includes manager, 'CBCentralManagerOptionRestoreIdentifierKey: OmiBleManager.restoreIdentifier'
    assert_match(/willRestoreState dict:.*?record\("restore_launch"\)/m, manager)
  end

  def test_saved_reconnect_manager_callbacks_with_suspended_timers
    manager = File.read(File.join(IOS_ROOT, 'Runner/Ble/OmiBleManager.swift'))
    signatures = [
      'private func hasEverConnected(', 'private func scheduleSavedRetry(', 'private func connectAfterAppWait(',
      'private func submitConnect(', 'private func setupRetryRemaining(',
      'private func canConnect(', 'private func issueConnect(', 'private func reconcileSavedReconnect(',
      'private func cancelConnectionWithoutCapture(', 'func centralManagerDidUpdateState(',
      'private func holdUntilDartAdopts(', 'private func startAdoptionHold(',
      '@objc private func watchForDartInBackground(', 'private func armHeadlessWake(', 'private func endAdoptionHold(',
      'func centralManager(_ central: CBCentralManager, willRestoreState ',
      'private func runSavedScanWindow(', 'private func endSavedScan(',
      'private func updateReconnectScan(', 'private func scanForKnownPendants(',
      'private var knownPendantsNeedUnfilteredScan', 'private func needsUnfilteredScan(',
      'private func isStranger(', 'func probePresence(', 'private func reportDiscoveryFailure(',
      'private func recoverCaptureConnection(', 'func disconnectPeripheral(',
      'func centralManager(_ central: CBCentralManager, didDiscover ',
      'func centralManager(_ central: CBCentralManager, didFailToConnect ',
      'func centralManager(_ central: CBCentralManager, didDisconnectPeripheral ',
      'private func emitPeripheralDisconnected(',
      'func releaseCentralForPicker(', 'func restoreCentralAfterPicker(', 'private func finishPickerRestore(',
    ]
    methods = signatures.map do |signature|
      start = manager.index("    #{signature}")
      raise "missing production method #{signature}" unless start
      finish = manager.index("\n    }", start) + "\n    }".length
      manager[start...finish]
    end.join("\n")
    # Replace only radio/scheduler boundaries, preserving production control flow.
    methods = methods.gsub(/(@objc )?private func/, 'func')
      .gsub(/\bCBCentralManager\b/, 'TestCentral').gsub(/\bCBPeripheral\b/, 'TestPeripheral')
      .gsub(/\bPigeonError\b/, 'TestDeliveryError')
      .gsub('UIApplication.shared', 'TestApplication.shared')
      .gsub('CBManager.authorization', 'self.bluetoothAuthorization')
      .gsub('canDrainAfterRelaunch(uuid)', 'canDrainAfterRelaunch(uuid, defaults: reconnectDefaults)')
      .gsub('DispatchWorkItem', 'TestWorkItem')
      .gsub('DispatchQueue.main.asyncAfter', 'self.queue.asyncAfter')
      .gsub('DispatchQueue.main.async {', 'self.queue.async {')
      .gsub('ProcessInfo.processInfo.systemUptime', 'self.queue.now')
      .gsub('reconnectClock()', '(self.queue.now + self.queue.slept)')
      .gsub('.now()', 'self.queue.now').gsub('.milliseconds(200)', '0.2')
    template = File.read(File.join(__dir__, 'omi_saved_reconnect_manager_test.swift'))
    harness = template.sub('    // Production methods are inserted here by the Ruby runner.', methods)
    drain = File.read(File.join(IOS_ROOT, 'Runner/Limitless/LimitlessFlashDrainEngine.swift'))
    drain_policy = [
      drain[/^    private static let limitlessServiceUuid = .*$/],
      drain[/^    private static let limitlessRxCharUuid = .*$/],
      drain[/^    private struct Config \{.*?^    \}/m],
      drain[/^    func canDrainAfterRelaunch\(.*?^    \}/m],
      drain[/^    private func loadConfig\(.*?^    \}/m],
    ]
    refute_includes drain_policy, nil
    harness = harness.sub('    // Production flash admission is inserted here by the Ruby runner.', drain_policy.join("\n"))
    # Dart managing the pendant is what ends the headless-relaunch hold.
    assert_match(/func connectPeripheral\(uuid: String\) \{\s+dartConnectionTargets\.insert\(uuid\)\s+endAdoptionHold\(adopted: uuid\)/, manager)
    assert_match(/didConnect peripheral: CBPeripheral\).*?guard canConnect\(uuid\), !headlessRetiringLinks\.contains\(uuid\) else \{\s+cancelConnectionWithoutCapture.*?discoverServices\(/m, manager)
    # Leaving the app is when a pendant Dart has not taken needs its hold or its wake.
    assert_match(/selector: #selector\(watchForDartInBackground\), name: UIApplication\.didEnterBackgroundNotification/, manager)
    # A connection ends the request the connect pacing tracks.
    assert_match(/didConnect peripheral: CBPeripheral\).*?connectPacing\.settled\(uuid\).*?guard canConnect\(uuid\)/m, manager)
    # A wake's connection gives Dart another hold.
    assert_match(/cancelConnectionWithoutCapture\(peripheral, uuid: uuid\)\s+if adoptionHold\.owesWake\(uuid\) \{ holdUntilDartAdopts\(uuid\) \}\s+return/, manager)
    Dir.mktmpdir('omi-reconnect-manager') do |directory|
      source = File.join(directory, 'harness.swift')
      binary = File.join(directory, 'test')
      File.write(source, harness)
      stdout, stderr, compile = Open3.capture3('swiftc', '-parse-as-library', POLICY_SOURCE,
        File.join(IOS_ROOT, 'Runner/Ble/OmiBlePairingPolicy.swift'),
        File.join(IOS_ROOT, 'Runner/SafeFoundationSinks.swift'),
        File.join(IOS_ROOT, 'Runner/Ble/OmiCaptureHealth.swift'),
        File.join(IOS_ROOT, 'Runner/Ble/OmiBleEnergyPolicy.swift'),
        File.join(IOS_ROOT, 'Runner/Ble/OmiDeviceHealthStore.swift'), source, '-o', binary)
      assert compile.success?, "manager harness compile failed:\n#{stdout}\n#{stderr}"
      stdout, stderr, run = Open3.capture3(binary)
      assert run.success?, "manager callback assertions failed:\n#{stdout}\n#{stderr}"
    end
  end

  def test_pairing_recovery_classifies_only_authentication_and_encryption_att_errors
    Dir.mktmpdir('omi-ble-connection-policy') do |directory|
      harness = File.join(directory, 'main.swift')
      binary = File.join(directory, 'omi-ble-connection-policy-test')
      File.write(harness, <<~SWIFT)
        import CoreBluetooth
        import Foundation

        @main
        struct OmiBleConnectionPolicyTestHarness {
            static func main() {
                let suite = "omi-reconnect-test-" + UUID().uuidString
                let defaults = UserDefaults(suiteName: suite)!
                defer { defaults.removePersistentDomain(forName: suite) }
                let saved = "00000000-0000-0000-0000-000000000001"
                let other = "00000000-0000-0000-0000-000000000002"
                var intent = OmiSavedReconnectIntent(defaults: defaults)
                intent.configure(saved, enabled: true)
                // A remote disconnect owes a request immediately, irrespective of capture.
                precondition(intent.action(saved, poweredOn: true, state: .disconnected) == .connect)
                // A cancelled capture-recovery continuation cannot turn native
                // transport release into a persisted manual disconnect.
                precondition(intent.releaseTransport(saved))
                intent = OmiSavedReconnectIntent(defaults: defaults)
                precondition(intent.action(saved, poweredOn: true, state: .connecting) == .keepPending)
                precondition(!intent.blocked.contains(saved))
                // applicationWillTerminate cleanup must preserve saved OS requests
                // without turning termination into a durable manual disconnect.
                precondition(intent.terminationTargets([saved, other]) == [other])
                // Kill/relaunch without Flutter or a restored peripheral: scan until found.
                intent = OmiSavedReconnectIntent(defaults: defaults)
                precondition(intent.action(saved, poweredOn: true, state: nil) == .scan)
                precondition(intent.action(saved, poweredOn: false, state: nil) == .waitForAdapter)
                // State restoration retains the pending request rather than timing it out.
                for _ in 0..<1000 {
                    precondition(intent.action(saved, poweredOn: true, state: .connecting) == .keepPending)
                }
                precondition(intent.action(saved, poweredOn: true, state: .disconnecting) == .keepPending)
                precondition(intent.action(saved, poweredOn: true, state: .connected) == .connected)
                precondition(intent.action(other, poweredOn: true, state: .disconnected) == .suppressed)
                // A capture health denial is not a change to native reconnect intent.
                let health = OmiCaptureHealth(persist: { _ in true })
                health.authorize(true, now: 100)
                health.disconnected(recovering: false, now: 101)
                health.authorize(false, now: 102)
                precondition(health.reason == "capture_denied")
                precondition(intent.action(saved, poweredOn: true, state: .disconnected) == .connect)
                // Explicit suppression survives a new process and stale restoration.
                intent.configure(saved, enabled: false)
                precondition(!intent.releaseTransport(saved))
                precondition(intent.terminationTargets([saved, other]) == [saved, other])
                intent = OmiSavedReconnectIntent(defaults: defaults)
                precondition(intent.action(saved, poweredOn: true, state: .connecting) == .suppressed)
                precondition(intent.action(saved, poweredOn: true, state: .connected) == .suppressed)
                intent.configure(saved, enabled: true)
                precondition(intent.action(saved, poweredOn: true, state: .disconnected) == .suppressed)
                intent.resume(saved) // Only explicit manageDevice clears the native user block.
                precondition(intent.action(saved, poweredOn: true, state: .disconnected) == .connect)
                intent.configure(saved, enabled: false)
                intent.configure(other, enabled: true)
                intent = OmiSavedReconnectIntent(defaults: defaults)
                precondition(intent.action(saved, poweredOn: true, state: nil) == .suppressed)
                precondition(intent.action(other, poweredOn: true, state: nil) == .scan)
                // Account deletion: nothing saved or blocked outlives the account, across a relaunch.
                intent.suppress(saved)
                precondition(intent.clearAll() == [other])
                precondition(intent.saved.isEmpty && intent.blocked.isEmpty)
                intent = OmiSavedReconnectIntent(defaults: defaults)
                precondition(intent.saved.isEmpty && intent.blocked.isEmpty)
                precondition(intent.action(other, poweredOn: true, state: nil) == .suppressed)
                intent.configure(saved, enabled: true)
                precondition(intent.action(saved, poweredOn: true, state: .disconnected) == .connect,
                             "a cleared block never suppresses the next account's pairing")

                var telemetry = OmiSavedReconnectTelemetry()
                precondition(telemetry.admit("attempted"))
                for _ in 0..<10000 { precondition(!telemetry.admit("attempted")) }
                for i in 0..<6 { precondition(telemetry.admit("failed:" + String(i))) }
                precondition(!telemetry.admit("failed:extra"))
                precondition(telemetry.admit("connected"))
                precondition(!telemetry.admit("connected"))

                precondition(OmiBleConnectionPolicy.savedRetryAllowed(saved: true, everConnected: false, manual: false, pairingLost: false))
                precondition(!OmiBleConnectionPolicy.savedRetryAllowed(saved: false, everConnected: false, manual: false, pairingLost: false))
                precondition(!OmiBleConnectionPolicy.savedRetryAllowed(saved: true, everConnected: true, manual: true, pairingLost: false))
                precondition(!OmiBleConnectionPolicy.savedRetryAllowed(saved: true, everConnected: true, manual: false, pairingLost: true))
                precondition(OmiBleConnectionPolicy.savedRetryDelay(attempt: 1) == 1)
                precondition(OmiBleConnectionPolicy.savedRetryDelay(attempt: 1000) == 60)
                precondition(OmiBleConnectionPolicy.readyRecoveryAction(
                    peripheralState: .connected,
                    nativeReady: true,
                    hasCompleteServices: true,
                    discoveryInFlight: false
                ) == .replayReady)
                precondition(OmiBleConnectionPolicy.readyRecoveryAction(
                    peripheralState: .connected,
                    nativeReady: false,
                    hasCompleteServices: true,
                    discoveryInFlight: false
                ) == .hydrateReady)
                precondition(OmiBleConnectionPolicy.readyRecoveryAction(
                    peripheralState: .connected,
                    nativeReady: false,
                    hasCompleteServices: true,
                    discoveryInFlight: true
                ) == .hydrateReady)
                precondition(OmiBleConnectionPolicy.readyRecoveryAction(
                    peripheralState: .connected,
                    nativeReady: true,
                    hasCompleteServices: false,
                    discoveryInFlight: false
                ) == .discoverServices)
                precondition(OmiBleConnectionPolicy.readyRecoveryAction(
                    peripheralState: .connected,
                    nativeReady: false,
                    hasCompleteServices: false,
                    discoveryInFlight: true
                ) == .awaitDiscovery)
                precondition(OmiBleConnectionPolicy.readyRecoveryAction(
                    peripheralState: .disconnected,
                    nativeReady: true,
                    hasCompleteServices: true,
                    discoveryInFlight: true
                ) == .connect)
                precondition(OmiBleConnectionPolicy.discoveryIsActive(startedAt: 100, now: 114))
                precondition(!OmiBleConnectionPolicy.discoveryIsActive(startedAt: 100, now: 115))
                precondition(OmiBleConnectionPolicy.discoveryFailureAction(
                    peripheralState: .connected, nativeReady: false, requestPending: true, retries: 0
                ) == .retry)
                precondition(OmiBleConnectionPolicy.discoveryFailureAction(
                    peripheralState: .connected, nativeReady: false, requestPending: true, retries: 1
                ) == .fail)
                precondition(OmiBleConnectionPolicy.discoveryFailureAction(
                    peripheralState: .connected, nativeReady: false, requestPending: false, retries: 0
                ) == .ignore)
                precondition(OmiBleConnectionPolicy.discoveryFailureAction(
                    peripheralState: .disconnected, nativeReady: false, requestPending: true, retries: 0
                ) == .ignore)

                // A cached live link is never reused during a physical capture reset.
                precondition(OmiBleConnectionPolicy.readyRecoveryAction(
                    peripheralState: .connected, nativeReady: true, hasCompleteServices: true,
                    discoveryInFlight: false, captureResetInProgress: true
                ) == .awaitCaptureReset)
                precondition(!OmiBleConnectionPolicy.captureResetCanConnect(
                    disconnectObserved: false, alreadyReconnected: false, authorized: true, pairingLost: false
                ))
                precondition(OmiBleConnectionPolicy.captureResetCanConnect(
                    disconnectObserved: true, alreadyReconnected: false, authorized: true, pairingLost: false
                ))
                precondition(!OmiBleConnectionPolicy.captureResetCanConnect(
                    disconnectObserved: true, alreadyReconnected: true, authorized: true, pairingLost: false
                ))
                precondition(!OmiBleConnectionPolicy.captureResetCanConnect(
                    disconnectObserved: true, alreadyReconnected: false, authorized: false, pairingLost: false
                ))
                precondition(!OmiBleConnectionPolicy.captureResetCanConnect(
                    disconnectObserved: true, alreadyReconnected: false, authorized: true, pairingLost: true
                ))
                for source in ["restore", "replay", "hydrate"] {
                    precondition(!OmiBleConnectionPolicy.captureResetReady(
                        disconnectObserved: true, freshConnection: true, source: source
                    ))
                }
                precondition(!OmiBleConnectionPolicy.captureResetReady(
                    disconnectObserved: false, freshConnection: true, source: "discovery"
                ))
                precondition(!OmiBleConnectionPolicy.captureResetReady(
                    disconnectObserved: true, freshConnection: false, source: "discovery"
                ))
                precondition(OmiBleConnectionPolicy.captureResetReady(
                    disconnectObserved: true, freshConnection: true, source: "discovery"
                ))

                let recoveryCodes = [
                    CBATTError.insufficientAuthentication.rawValue,
                    CBATTError.insufficientAuthorization.rawValue,
                    CBATTError.insufficientEncryptionKeySize.rawValue,
                    CBATTError.insufficientEncryption.rawValue,
                ]
                for code in recoveryCodes {
                    let error = NSError(domain: CBATTErrorDomain, code: code)
                    precondition(OmiBleConnectionPolicy.requiresPairingRecovery(error))
                }

                precondition(!OmiBleConnectionPolicy.requiresPairingRecovery(nil))
                precondition(!OmiBleConnectionPolicy.requiresPairingRecovery(
                    NSError(domain: CBATTErrorDomain, code: CBATTError.attributeNotFound.rawValue)
                ))
                precondition(!OmiBleConnectionPolicy.requiresPairingRecovery(
                    NSError(domain: "unrelated", code: CBATTError.insufficientAuthentication.rawValue)
                ))
            }
        }
      SWIFT

      stdout, stderr, compile_status = Open3.capture3(
        'swiftc',
        '-parse-as-library',
        POLICY_SOURCE,
        File.join(IOS_ROOT, 'Runner', 'SafeFoundationSinks.swift'),
        File.join(IOS_ROOT, 'Runner', 'Ble', 'OmiCaptureHealth.swift'),
        harness,
        '-o',
        binary,
      )
      assert compile_status.success?, "swiftc failed:\n#{stdout}\n#{stderr}"

      stdout, stderr, run_status = Open3.capture3(binary)
      assert run_status.success?, "policy assertions failed:\n#{stdout}\n#{stderr}"
    end
  end

  # The flash drain's fragment reassembly, run: a message is emitted only with every fragment
  # `0 ..< numFrags`, fragments outside their message are dropped, and lost fragments stay bounded.
  def test_limitless_fragment_assembler
    drain = File.read(File.join(IOS_ROOT, 'Runner/Limitless/LimitlessFlashDrainEngine.swift'))
    assembler = drain[/^struct LimitlessFragmentAssembler \{.*?^\}\n/m]
    refute_nil assembler
    process = drain[/private func processPacket\(_ data: Data, uid: String\) \{.*?^    \}/m]
    assert_includes process, 'let complete = fragments.add('
    Dir.mktmpdir('omi-limitless-fragments') do |directory|
      source = File.join(directory, 'main.swift')
      binary = File.join(directory, 'test')
      File.write(source, <<~SWIFT)
        import Foundation

        #{assembler}

        @main
        struct LimitlessFragmentAssemblerTest {
            static func main() {
                var a = LimitlessFragmentAssembler()
                precondition(a.add(index: 7, seq: 2, numFrags: 3, payload: Data([5, 6])) == nil)
                precondition(a.add(index: 7, seq: 0, numFrags: 3, payload: Data([1, 2])) == nil)
                precondition(a.add(index: 7, seq: 1, numFrags: 3, payload: Data([3, 4])) == Data([1, 2, 3, 4, 5, 6]))
                precondition(a.pending == 0)
                precondition(a.add(index: 0, seq: 0, numFrags: 1, payload: Data([9])) == Data([9]))

                // An out-of-range sequence never fills a hole (before: three entries spliced without seq 1).
                precondition(a.add(index: 1, seq: 0, numFrags: 3, payload: Data([1])) == nil)
                precondition(a.add(index: 1, seq: 2, numFrags: 3, payload: Data([3])) == nil)
                precondition(a.add(index: 1, seq: 5, numFrags: 3, payload: Data([0xEE])) == nil)
                precondition(a.add(index: 1, seq: -1, numFrags: 3, payload: Data([0xEE])) == nil)
                precondition(a.add(index: 1, seq: 1, numFrags: 3, payload: Data([2])) == Data([1, 2, 3]))
                precondition(a.add(index: 2, seq: 0, numFrags: 0, payload: Data([1])) == nil)
                precondition(a.add(index: 2, seq: 0, numFrags: -2, payload: Data([1])) == nil)
                precondition(a.pending == 0)

                // A count that shrinks needs every fragment of the new count, not just as many entries.
                precondition(a.add(index: 4, seq: 3, numFrags: 4, payload: Data([0xEE])) == nil)
                precondition(a.add(index: 4, seq: 1, numFrags: 2, payload: Data([2])) == nil)
                precondition(a.add(index: 4, seq: 0, numFrags: 2, payload: Data([1])) == Data([1, 2]))

                // A stale fragment inside the new range must not fill a gap (parity with Android/Dart).
                precondition(a.add(index: 1, seq: 1, numFrags: 4, payload: Data([0xEE])) == nil)
                precondition(a.add(index: 1, seq: 0, numFrags: 2, payload: Data([1])) == nil)
                precondition(a.pending == 1)
                precondition(a.add(index: 1, seq: 1, numFrags: 2, payload: Data([2])) == Data([1, 2]))
                precondition(a.pending == 0)

                // A count that grows drops stale fragments from the smaller count.
                precondition(a.add(index: 3, seq: 0, numFrags: 2, payload: Data([0xEE])) == nil)
                precondition(a.add(index: 3, seq: 1, numFrags: 3, payload: Data([2])) == nil)
                precondition(a.add(index: 3, seq: 2, numFrags: 3, payload: Data([3])) == nil)
                precondition(a.pending == 1)
                precondition(a.add(index: 3, seq: 0, numFrags: 3, payload: Data([1])) == Data([1, 2, 3]))
                precondition(a.pending == 0)

                // Every message loses a fragment: the buffer stays bounded and a fresh one still completes.
                let bound = 2 * LimitlessFragmentAssembler.window + 1
                for index in 0 ..< 10_000 {
                    precondition(a.add(index: index, seq: 0, numFrags: 2, payload: Data([1])) == nil)
                    precondition(a.pending <= bound)
                }
                precondition(a.add(index: 9_999, seq: 1, numFrags: 2, payload: Data([2])) == Data([1, 2]))
                // An index that restarts evicts the old messages; extreme indices never trap.
                for index in 0 ..< 100 { _ = a.add(index: index, seq: 0, numFrags: 2, payload: Data([1])) }
                precondition(a.pending <= bound)
                _ = a.add(index: Int.min, seq: 0, numFrags: 2, payload: Data())
                for index in 0 ..< 100 { _ = a.add(index: Int.max - index, seq: 0, numFrags: 2, payload: Data()) }
                precondition(a.pending <= bound)
                a.reset()
                precondition(a.pending == 0)
                print("limitless fragment assembler: ok")
            }
        }
      SWIFT
      stdout, stderr, compile = Open3.capture3('swiftc', '-parse-as-library', source, '-o', binary)
      assert compile.success?, "swiftc failed:\n#{stdout}\n#{stderr}"
      stdout, stderr, run = Open3.capture3(binary)
      assert run.success?, "fragment assembler assertions failed:\n#{stdout}\n#{stderr}"
    end
  end
end
