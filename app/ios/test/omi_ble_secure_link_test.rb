# frozen_string_literal: true

require 'minitest/autorun'
require 'open3'
require 'tmpdir'

# Native capture work for a pendant that needs an encrypted, bonded link waits
# for a protected read on the current connection (OmiBleSecureLink.swift).
class OmiBleSecureLinkTest < Minitest::Test
  IOS_ROOT = File.expand_path('..', __dir__)
  GATE_SOURCE = File.join(IOS_ROOT, 'Runner', 'Ble', 'OmiBleSecureLink.swift')
  SINKS_SOURCE = File.join(IOS_ROOT, 'Runner', 'SafeFoundationSinks.swift')
  MANAGER_SOURCE = File.join(IOS_ROOT, 'Runner', 'Ble', 'OmiBleManager.swift')

  def test_gate_holds_native_work_until_the_current_link_is_proven
    Dir.mktmpdir('omi-ble-secure-link') do |directory|
      harness = File.join(directory, 'main.swift')
      binary = File.join(directory, 'omi-ble-secure-link-test')
      File.write(harness, <<~SWIFT)
        import Foundation

        @main
        struct OmiBleSecureLinkTestHarness {
            static func main() {
                let suite = "omi-ble-secure-link-test-\\(ProcessInfo.processInfo.processIdentifier)"
                let defaults = UserDefaults(suiteName: suite)!
                defaults.removePersistentDomain(forName: suite)
                var gate = OmiBleSecureLinkGate(defaults: defaults)
                let omi = "PENDANT-1"
                var ran: [String] = []

                // Firmware without the bit (or a short read) needs no proof.
                gate.learnFeatures(omi, value: Data([0x00, 0x04, 0x00, 0x00]))
                gate.learnFeatures(omi, value: Data([0x00, 0x10]))
                precondition(!gate.requiresProof(omi))
                gate.connected(omi)
                precondition(gate.admitNow(omi) { ran.append("never held") })

                // The encrypted-link bit is learned from the relayed features read.
                gate.learnFeatures(omi, value: Data([0x00, 0x14, 0x00, 0x00]))
                precondition(gate.requiresProof(omi))

                // Restoration with a retained CCC after a cold launch: a fresh gate
                // already knows the pendant, and a link restored without didConnect
                // holds capture until a protected read succeeds on it.
                var restored = OmiBleSecureLinkGate(defaults: defaults)
                precondition(restored.requiresProof(omi))
                let restoredLink = restored.ensureLink(omi)
                precondition(restored.ensureLink(omi) == restoredLink)
                precondition(!restored.admitNow(omi) { ran.append("restored capture") })
                precondition(!restored.isVerified(omi))
                for action in restored.proven(omi, link: restoredLink) { action() }
                precondition(ran == ["restored capture"] && restored.isVerified(omi))
                precondition(restored.admitNow(omi) { ran.append("unused") })

                // A proof from an earlier connection never counts, and work held
                // for it is dropped when the link is replaced.
                ran = []
                let first = gate.connected(omi)
                precondition(!gate.admitNow(omi) { ran.append("first link") })
                let second = gate.connected(omi)
                precondition(gate.proven(omi, link: first).isEmpty && !gate.isVerified(omi))
                precondition(!gate.admitNow(omi) { ran.append("second link") })
                for action in gate.proven(omi, link: second) { action() }
                precondition(ran == ["second link"] && gate.isVerified(omi))
                gate.connected(omi)
                precondition(!gate.isVerified(omi))

                // Other devices (Limitless, unknown) are never held.
                precondition(gate.admitNow("LIMITLESS-1") { })
                defaults.removePersistentDomain(forName: suite)
            }
        }
      SWIFT

      stdout, stderr, status = Open3.capture3('swiftc', '-parse-as-library', GATE_SOURCE, SINKS_SOURCE, harness, '-o',
                                              binary)
      assert status.success?, "compile failed: #{stderr}\n#{stdout}"
      stdout, stderr, status = Open3.capture3(binary)
      assert status.success?, "run failed: #{stderr}\n#{stdout}"
    end
  end

  def test_manager_routes_native_capture_work_through_the_gate
    manager = File.read(MANAGER_SOURCE)
    ready = manager[/private func completeDeviceReady\(.*?^    }/m]
    refute_nil ready
    assert_match(/secureLink\.admitNow\(uuid, subscribe\)/, ready, 'recovery audio CCC must wait for the proof')
    notify = manager[/private func notifyFlutterDeviceReady\(.*?^    }/m]
    refute_nil notify
    assert_match(/let captureNow = secureLink\.admitNow\(uuid\)/, notify, 'restored capture must wait for the proof')
    assert_match(/startSecureLinkProbe\(uuid, link: link, attempt: 0\)/, notify)
    # Capture is admitted only from the held closure, never directly in the function body.
    assert_match(/let admitSession = \{ \[weak self\] in\s+guard let self else \{ return \}\s+if captureSession\(uuid\)\.ready\(/, notify)
    assert_equal 1, notify.scan('captureSession(uuid).ready(').length, 'capture admitted outside the gate'
    assert_match(/if captureNow \{ admitSession\(\) \}/, notify)
    value = manager[/func peripheral\(_ peripheral: CBPeripheral, didUpdateValueFor characteristic.*?^    }/m]
    assert_match(/secureLink\.learnFeatures\(uuid, value: value\)/, value)
    assert_match(/secureLink\.proven\(uuid, link: link\)/, value)
    connect = manager[/func centralManager\(_ central: CBCentralManager, didConnect peripheral.*?^    }/m]
    assert_match(/secureLink\.connected\(uuid\)/, connect)
  end
end
