# frozen_string_literal: true

require 'minitest/autorun'
require 'open3'
require 'tmpdir'

class OmiPendingVoiceQuestionTest < Minitest::Test
  def test_native_question_file_matches_dart_voice_session
    root = File.expand_path('../Runner/Ble', __dir__)
    manager = File.read(File.join(root, 'OmiBleManager.swift'))
    assert_includes manager, 'voiceQuestionTapBeforeFlutter(uuid: uuid)'
    assert_includes manager, 'OmiPendingVoiceQuestion(ownerUid: owner, peripheralUuid: uuid, startedAt: Date())'
    assert_includes manager, 'if pendingVoiceQuestion?.peripheralUuid == uuid { pendingVoiceQuestion?.append(packet: data) }'
    assert_match(/func setFlutterApi\(_ api: BleFlutterApi\) \{\s+\/\/[^\n]*\n\s+finishVoiceQuestionBeforeFlutter\(\)/, manager)
    Dir.mktmpdir('omi-pending-voice-question') do |directory|
      binary = File.join(directory, 'pending')
      stdout, stderr, status = Open3.capture3('swiftc', '-parse-as-library',
        File.join(root, 'OmiCaptureHealth.swift'), File.join(root, 'OmiBleCaptureSession.swift'),
        File.expand_path('../Runner/SafeFoundationSinks.swift', __dir__),
        File.join(__dir__, 'omi_pending_voice_question_test.swift'), '-o', binary)
      assert status.success?, "compile failed:\n#{stdout}\n#{stderr}"
      stdout, stderr, status = Open3.capture3(binary)
      assert status.success?, "pending voice question failed:\n#{stdout}\n#{stderr}"
      assert_equal "ok\n", stdout
    end
  end

  # Runs the shipped tap handler against stand-ins for Firebase, Bluetooth and the drop counter.
  def test_only_the_account_firebase_names_at_the_first_tap_owns_a_question
    manager = File.read(File.expand_path('../Runner/Ble/OmiBleManager.swift', __dir__))
    handler = manager[/    private func voiceQuestionTapBeforeFlutter.*?(?=    private func beginPairingRecovery)/m]
    Dir.mktmpdir('omi-voice-question-owner') do |directory|
      harness = File.join(directory, 'main.swift')
      binary = File.join(directory, 'owner')
      File.write(harness, <<~SWIFT)
        import Foundation
        enum FirebaseApp { static var configured = true; static func app() -> Bool? { configured ? true : nil } }
        struct User { let uid: String; let isAnonymous: Bool }
        final class Auth { static let shared = Auth(); static func auth() -> Auth { shared }; var currentUser: User? }
        struct FlutterStandardTypedData { let bytes: Data }
        enum OmiBluetoothLaunchDiagnostics { static var drops = 0; static func recordButtonTapBeforeFlutter() { drops += 1 } }
        struct OmiPendingVoiceQuestion {
          static let maxSeconds: TimeInterval = 15
          static var saved: [String] = []
          let ownerUid: String; let peripheralUuid: String; let startedAt: Date
          let frames: [Data] = []
          static func directory() -> URL? { nil }
          func save(in _: URL?) -> Bool { Self.saved.append(ownerUid); return true }
        }
        final class Manager {
          static let speakerServiceUuid = "", speakerCharUuid = ""
          var pendingVoiceQuestion: OmiPendingVoiceQuestion?
          var pendingVoiceQuestionRevision = 0
          var pulses: [UInt8] = []
          func writeCharacteristic(peripheralUuid: String, serviceUuid: String, characteristicUuid: String,
                                   data: FlutterStandardTypedData, completion: (Bool) -> Void) { pulses += data.bytes }
          func logBle(uuid: String, event: String, detail: String) {}
          func tap() { voiceQuestionTapBeforeFlutter(uuid: "PENDANT-1") }
        #{handler}
        }
        // As a restored phone or a signed-out one has it: preferences name an account, Firebase does not.
        UserDefaults.standard.set("account-a", forKey: "flutter.uid")
        UserDefaults.standard.set("account-a", forKey: "flutter.pendantQuestionOwner")
        let manager = Manager()
        manager.tap()
        Auth.shared.currentUser = User(uid: "guest", isAnonymous: true)
        manager.tap()
        Auth.shared.currentUser = User(uid: "account-b", isAnonymous: false)
        FirebaseApp.configured = false
        manager.tap()
        precondition(manager.pendingVoiceQuestion == nil && manager.pulses.isEmpty, "\\(manager.pulses)")
        precondition(OmiBluetoothLaunchDiagnostics.drops == 3)
        FirebaseApp.configured = true
        manager.tap()
        Auth.shared.currentUser = nil
        manager.tap()
        precondition(manager.pulses == [1], "\\(manager.pulses)")
        precondition(OmiPendingVoiceQuestion.saved == ["account-b"], "\\(OmiPendingVoiceQuestion.saved)")
        print("ok")
      SWIFT
      output, status = Open3.capture2e('swiftc', harness, '-o', binary)
      assert status.success?, output
      output, status = Open3.capture2e(binary)
      assert_equal "ok\n", output
      assert status.success?
    end
  end
end
