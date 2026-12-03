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

                // Firmware without the bit (or a short read) needs no proof,
                // once classified on the current link.
                let plainLink = gate.connected(omi)
                gate.observeServices(omi, hasFeaturesCharacteristic: true, link: plainLink)
                precondition(gate.needsClassification(omi))
                precondition(!gate.isAdmitted(omi))
                precondition(!gate.isAudioAdmitted(omi))
                precondition(!gate.admitNow(omi) { ran.append("plain held") })
                // Short features read does not classify the link as plain.
                precondition(gate.learnFeatures(omi, value: Data([0x00, 0x10]), link: plainLink).isEmpty)
                precondition(gate.needsClassification(omi))
                // Features read from an earlier link never classifies the current link.
                precondition(gate.learnFeatures(omi, value: Data([0x00, 0x04, 0x00, 0x00]), link: plainLink - 1).isEmpty)
                precondition(gate.needsClassification(omi))
                // Valid plain features read on the current link releases held work.
                for action in gate.learnFeatures(omi, value: Data([0x00, 0x04, 0x00, 0x00]), link: plainLink) { action() }
                precondition(ran == ["plain held"])
                precondition(!gate.requiresProof(omi) && !gate.needsClassification(omi))
                precondition(gate.isAdmitted(omi) && gate.isAudioAdmitted(omi))

                // Restored cache with empty preferences: CV1 with features char
                // stays unclassified and holds capture/audio until features read
                // classifies it; when bit 12 is set it stays held until proven.
                ran = []
                var freshRestored = OmiBleSecureLinkGate(defaults: defaults)
                precondition(!freshRestored.requiresProof(omi))
                precondition(!freshRestored.isAudioAdmitted(omi))
                let freshLink = freshRestored.ensureLink(omi)
                freshRestored.observeServices(omi, hasFeaturesCharacteristic: true, link: freshLink)
                precondition(freshRestored.needsClassification(omi))
                precondition(!freshRestored.isAdmitted(omi) && !freshRestored.isAudioAdmitted(omi))
                precondition(!freshRestored.admitNow(omi) { ran.append("fresh restored capture") })
                // Features read with encrypted-link bit moves to requiresProof without admitting.
                precondition(freshRestored.learnFeatures(omi, value: Data([0x00, 0x14, 0x00, 0x00]), link: freshLink).isEmpty)
                precondition(freshRestored.requiresProof(omi) && !freshRestored.needsClassification(omi))
                precondition(!freshRestored.isAdmitted(omi) && !freshRestored.isAudioAdmitted(omi))
                precondition(ran.isEmpty)
                // Only a proof from the matching link admits capture and audio.
                precondition(freshRestored.proven(omi, link: freshLink + 1).isEmpty)
                precondition(!freshRestored.isAudioAdmitted(omi))
                for action in freshRestored.proven(omi, link: freshLink) { action() }
                precondition(ran == ["fresh restored capture"] && freshRestored.isVerified(omi) && freshRestored.isAudioAdmitted(omi))

                // Persisted restoration after cold launch already knows the pendant.
                ran = []
                var restored = OmiBleSecureLinkGate(defaults: defaults)
                precondition(restored.requiresProof(omi))
                let restoredLink = restored.ensureLink(omi)
                precondition(restored.ensureLink(omi) == restoredLink)
                restored.observeServices(omi, hasFeaturesCharacteristic: true, link: restoredLink)
                precondition(!restored.admitNow(omi) { ran.append("restored capture") })
                precondition(!restored.isVerified(omi) && !restored.isAudioAdmitted(omi))
                for action in restored.proven(omi, link: restoredLink) { action() }
                precondition(ran == ["restored capture"] && restored.isVerified(omi) && restored.isAudioAdmitted(omi))
                precondition(restored.admitNow(omi) { ran.append("unused") })

                // A proof or features read from an earlier connection never counts,
                // and work held for it is dropped when the link is replaced.
                ran = []
                gate = OmiBleSecureLinkGate(defaults: defaults)
                let first = gate.connected(omi)
                gate.observeServices(omi, hasFeaturesCharacteristic: true, link: first)
                precondition(!gate.admitNow(omi) { ran.append("first link") })
                let second = gate.connected(omi)
                gate.observeServices(omi, hasFeaturesCharacteristic: true, link: second)
                precondition(gate.proven(omi, link: first).isEmpty && !gate.isVerified(omi))
                precondition(gate.learnFeatures(omi, value: Data([0x00, 0x04, 0x00, 0x00]), link: first).isEmpty)
                precondition(!gate.admitNow(omi) { ran.append("second link") })
                for action in gate.proven(omi, link: second) { action() }
                precondition(ran == ["second link"] && gate.isVerified(omi))
                gate.connected(omi)
                precondition(!gate.isVerified(omi) && !gate.isAudioAdmitted(omi))

                // Non-CV1 devices without features char are classified plain immediately.
                let limitlessLink = gate.connected("LIMITLESS-1")
                gate.observeServices("LIMITLESS-1", hasFeaturesCharacteristic: false, link: limitlessLink)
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

  # A restored link with an empty preference store: nothing classified the
  # pendant yet, so native capture work waits for the current link's proof.
  def test_unclassified_restored_link_holds_capture_until_its_own_proof
    Dir.mktmpdir('omi-ble-secure-link-restored') do |directory|
      harness = File.join(directory, 'main.swift')
      binary = File.join(directory, 'omi-ble-secure-link-restored-test')
      File.write(harness, <<~SWIFT)
        import Foundation

        @main
        struct OmiBleRestoredLinkHarness {
            static func main() {
                let suite = "omi-ble-restored-link-test-\\(ProcessInfo.processInfo.processIdentifier)"
                let defaults = UserDefaults(suiteName: suite)!
                defaults.removePersistentDomain(forName: suite)
                var gate = OmiBleSecureLinkGate(defaults: defaults)
                let omi = "PENDANT-RESTORED"
                var ran: [String] = []
                let link = gate.ensureLink(omi)
                precondition(!gate.admitNow(omi) { ran.append("restored capture") }, "admitted before classification")
                precondition(gate.proven(omi, link: link + 1).isEmpty && ran.isEmpty)
                for action in gate.proven(omi, link: link) { action() }
                precondition(ran == ["restored capture"])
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
    assert_match(/secureLink\.observeServices\(uuid, hasFeaturesCharacteristic:/, notify,
                 'services must be observed before admitting capture')
    assert_match(/let captureNow = secureLink\.admitNow\(uuid\)/, notify, 'restored capture must wait for the proof')
    assert_match(/startSecureLinkClassificationOrProbe\(uuid, link: link, attempt: 0\)/, notify)
    # observeServices precedes admitNow so restored cache with empty UserDefaults cannot bypass classification.
    assert_operator notify.index('secureLink.observeServices('), :<, notify.index('secureLink.admitNow(')
    # Capture is admitted only from the held closure, never directly in the function body.
    assert_match(/let admitSession = \{ \[weak self\] in\s+guard let self else \{ return \}\s+if captureSession\(uuid\)\.ready\(/, notify)
    assert_equal 1, notify.scan('captureSession(uuid).ready(').length, 'capture admitted outside the gate'
    assert_match(/if captureNow \{ admitSession\(\) \}/, notify)
    # A read is bound to its owner when issued, not when queued.
    read_fn = manager[/func readCharacteristic\(.*?^    }/m]
    refute_nil read_fn
    refute_match(/currentLink|readValue/, read_fn, 'a queued read must not be bound or issued before its turn')
    issue = manager[/private func issueNextRead\(.*?^    }/m]
    refute_nil issue
    assert_match(/queue\.markIssued\(id: operationId, owner: OmiBleReadOwner\(\s+link: link, peripheral: ObjectIdentifier\(peripheral\), characteristic: ObjectIdentifier\(characteristic\)\)\)/, issue)
    assert_operator issue.index('queue.markIssued('), :<, issue.index('peripheral.readValue(for: characteristic)')
    value = manager[/func peripheral\(_ peripheral: CBPeripheral, didUpdateValueFor characteristic.*?^    }/m]
    refute_nil value
    # The owner is checked before anything is dequeued, completed or recovered.
    settle_idx = value.index('readQueues[key]?.settle(owner: owner)')
    refute_nil settle_idx
    owned_idx = value.index('if case .owned(let pending) = settled {')
    refute_nil owned_idx
    assert_operator value.index('beginPairingRecovery('), :>, owned_idx
    assert_operator value.index('pending.completion('), :>, owned_idx
    assert_operator value.index('secureLink.learnFeatures(uuid, value: data, link: opLink)'), :>, owned_idx
    assert_operator value.index('secureLink.proven(uuid, link: opLink)'), :>, owned_idx
    refute_match(/readCompletions|lateReadReply/, manager, 'the unbound read queue must be gone')
    # A timed-out proof, or a read whose late reply cannot be told apart, retires the link.
    timed_out = manager[/private func readTimedOut\(.*?^    }/m]
    refute_nil timed_out
    assert_match(/if secureLinkRead \|\| notifying \{\s+retireLink\(uuid, reason: "read_timeout"\)/, timed_out)
    assert_match(/retireLink\(uuid, reason: "read_reply_missing"\)/, timed_out)
    refute_match(/issueNextRead/, timed_out, 'a timed-out read must not let the next read take its late reply')
    retire = manager[/private func retireLink\(.*?^    }/m]
    assert_match(/secureLink\.disconnected\(uuid\)/, retire)
    cleanup = manager[/private func cleanupPeripheral\(.*?^    }/m]
    assert_match(/secureLink\.disconnected\(peripheralUuid\)/, cleanup, 'teardown must end admission')
    # Every link reads the features afresh, a known pendant's included.
    classify = manager[/private func startSecureLinkClassificationOrProbe\(.*?^    }/m]
    refute_nil classify
    assert_match(/guard secureLink\.needsFeatures\(uuid\) else \{/, classify)
    assert_operator classify.index('secureLink.needsFeatures(uuid)'), :<, classify.index('startSecureLinkProbe(')
    assert_match(/value\.data\.count >= 4 \{ return \}/, classify, 'a short features value must retry')
    # Audio notification path and repair closure must gate on fail-closed audio admission.
    assert_match(/if characteristic\.uuid == Self\.audioCharUuid \{\s+guard secureLink\.isAudioAdmitted\(uuid\) else \{ return \}/, value)
    capture_session = manager[/private func captureSession\(_ uuid: String\).*?^    }/m]
    refute_nil capture_session
    assert_match(/repair: \{ \[weak self\] done in\s+guard let self, self\.secureLink\.isAudioAdmitted\(uuid\) else \{ done\(false\); return \}/, capture_session)
    assert_match(/self\.secureLink\.currentLink\(uuid\) == link/, capture_session)
    connect = manager[/func centralManager\(_ central: CBCentralManager, didConnect peripheral.*?^    }/m]
    assert_match(/secureLink\.connected\(uuid\)/, connect)
  end

  # Reads are owned by the link, peripheral and characteristic they were issued
  # on: nothing else settles them, and a timed-out read's late reply never
  # reaches a later waiter.
  def test_read_queue_settles_only_for_the_issuing_owner
    run_harness('omi-ble-read-queue', <<~SWIFT)
      final class Object {}
      let pendant = Object(), replacement = Object(), features = Object(), rediscovered = Object()
      func owner(_ link: Int?, _ peripheral: Object, _ characteristic: Object) -> OmiBleReadOwner {
          OmiBleReadOwner(link: link, peripheral: ObjectIdentifier(peripheral), characteristic: ObjectIdentifier(characteristic))
      }
      var queue = OmiBleReadQueue<String>()
      queue.append(id: 1, waiter: "first")
      queue.append(id: 2, waiter: "second")
      queue.append(id: 3, waiter: "third")
      precondition(queue.next()?.id == 1)
      let issued = owner(7, pendant, features)
      queue.markIssued(id: 1, owner: issued)
      precondition(queue.next() == nil, "only the head is outstanding")
      // A callback from a replaced peripheral, a rediscovered characteristic or an
      // earlier link settles nothing and leaves the read outstanding.
      for stranger in [owner(7, replacement, features), owner(7, pendant, rediscovered), owner(6, pendant, features), owner(nil, pendant, features)] {
          guard case .unowned = queue.settle(owner: stranger) else { preconditionFailure("a stranger settled the read") }
      }
      guard case .owned(let first) = queue.settle(owner: issued), first == "first" else { preconditionFailure("owner not settled") }
      // The next read is bound when issued, on whatever link is current then.
      precondition(queue.next()?.id == 2)
      let second = owner(8, pendant, features)
      queue.markIssued(id: 2, owner: second)
      precondition(queue.expire(id: 1) == nil, "a stale timer expires nothing")
      guard let (expired, expiredOwner) = queue.expire(id: 2), expired == "second", expiredOwner == second else {
          preconditionFailure("timeout not taken")
      }
      // The late reply is still owed: nothing is issued, and when it comes it
      // settles no waiter.
      precondition(queue.next() == nil && queue.expired == second)
      guard case .lateReply = queue.settle(owner: second) else { preconditionFailure("late reply not consumed") }
      precondition(queue.next()?.id == 3 && queue.expired == nil)
      queue.markIssued(id: 3, owner: second)
      guard case .owned(let third) = queue.settle(owner: second), third == "third" else { preconditionFailure("third lost") }
      precondition(queue.isEmpty)
      // Teardown hands back every waiter, issued or queued, and forgets a late reply.
      queue.append(id: 4, waiter: "fourth")
      queue.append(id: 5, waiter: "fifth")
      queue.markIssued(id: 4, owner: second)
      _ = queue.expire(id: 4)
      precondition(queue.drain() == ["fifth"] && queue.isEmpty && queue.next() == nil)
      // An entry that could not be issued is removed without touching the outstanding one.
      queue.append(id: 6, waiter: "sixth")
      queue.append(id: 7, waiter: "seventh")
      queue.markIssued(id: 6, owner: second)
      precondition(queue.remove(id: 6) == nil && queue.remove(id: 7) == "seventh")
    SWIFT
  end

  # A disconnect ends admission at once, and every link (a known pendant's
  # included) reads the features in full before its proof.
  def test_teardown_ends_admission_and_every_link_reads_features
    run_harness('omi-ble-teardown', <<~SWIFT)
      let suite = "omi-ble-teardown-test-\\(ProcessInfo.processInfo.processIdentifier)"
      let defaults = UserDefaults(suiteName: suite)!
      defaults.removePersistentDomain(forName: suite)
      var gate = OmiBleSecureLinkGate(defaults: defaults)
      let omi = "PENDANT-TEARDOWN"
      var ran: [String] = []
      let link = gate.connected(omi)
      gate.observeServices(omi, hasFeaturesCharacteristic: true, link: link)
      precondition(gate.needsFeatures(omi))
      // A short value does not count as the features read.
      _ = gate.learnFeatures(omi, value: Data([0x00, 0x10]), link: link)
      precondition(gate.needsFeatures(omi))
      _ = gate.learnFeatures(omi, value: Data([0x00, 0x10, 0x00, 0x00]), link: link)
      precondition(!gate.needsFeatures(omi) && gate.requiresProof(omi))
      precondition(!gate.admitNow(omi) { ran.append("held") })
      for action in gate.proven(omi, link: link) { action() }
      precondition(ran == ["held"] && gate.isAdmitted(omi) && gate.isAudioAdmitted(omi))
      gate.disconnected(omi)
      precondition(gate.currentLink(omi) == nil && !gate.isVerified(omi))
      precondition(!gate.isAdmitted(omi) && !gate.isAudioAdmitted(omi))
      precondition(gate.proven(omi, link: link).isEmpty && !gate.isVerified(omi))
      // Held work for the ended link is dropped.
      let next = gate.connected(omi)
      precondition(!gate.admitNow(omi) { ran.append("dropped") })
      gate.disconnected(omi)
      let after = gate.connected(omi)
      gate.observeServices(omi, hasFeaturesCharacteristic: true, link: after)
      // The pendant is known now, and its new link still reads the features first.
      precondition(next != after && gate.requiresProof(omi) && gate.needsFeatures(omi))
      for action in gate.proven(omi, link: after) { action() }
      precondition(ran == ["held"])
      // Without the features characteristic there is nothing to read.
      let plain = gate.connected("LIMITLESS-1")
      gate.observeServices("LIMITLESS-1", hasFeaturesCharacteristic: false, link: plain)
      precondition(!gate.needsFeatures("LIMITLESS-1"))
      defaults.removePersistentDomain(forName: suite)
    SWIFT
  end

  private

  def run_harness(name, body)
    Dir.mktmpdir(name) do |directory|
      harness = File.join(directory, 'main.swift')
      binary = File.join(directory, name)
      File.write(harness, "import Foundation\n\n#{body}")
      stdout, stderr, status = Open3.capture3('swiftc', GATE_SOURCE, SINKS_SOURCE, harness, '-o', binary)
      assert status.success?, "compile failed: #{stderr}\n#{stdout}"
      stdout, stderr, status = Open3.capture3(binary)
      assert status.success?, "run failed: #{stderr}\n#{stdout}"
    end
  end

end
