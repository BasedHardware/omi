# frozen_string_literal: true

require 'minitest/autorun'
require 'open3'
require 'tmpdir'

class OmiPendingVoiceQuestionTest < Minitest::Test
  def test_native_question_file_matches_dart_voice_session
    root = File.expand_path('../Runner/Ble', __dir__)
    manager = File.read(File.join(root, 'OmiBleManager.swift'))
    assert_includes manager, 'voiceQuestionTapBeforeFlutter(uuid: uuid)'
    assert_includes manager, 'OmiPendantButtonMapping.fromUserDefaults().isAskTrigger(data)'
    assert_match(/guard let owner = UserDefaults\.standard\.string\(forKey: "flutter\.uid"\), !owner\.isEmpty else/, manager)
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
end
