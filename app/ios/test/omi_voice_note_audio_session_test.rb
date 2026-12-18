# frozen_string_literal: true

require 'minitest/autorun'
require 'open3'
require 'tmpdir'

# SCA-8950: voice-note audio-session release never tears down a call's session.
class OmiVoiceNoteAudioSessionTest < Minitest::Test
  IOS_ROOT = File.expand_path('..', __dir__)

  def test_policy_behavior
    Dir.mktmpdir('omi-voice-note-audio-session') do |directory|
      binary = File.join(directory, 'omi-voice-note-audio-session-test')
      sources = [
        File.join(IOS_ROOT, 'Runner/PhoneCalls/OmiVoiceNoteAudioSession.swift'),
        File.join(__dir__, 'omi_voice_note_audio_session_test.swift')
      ]
      output, status = Open3.capture2e('swiftc', '-parse-as-library', *sources, '-o', binary)
      assert status.success?, output
      output, status = Open3.capture2e(binary)
      assert status.success?, output
    end
  end

  def test_call_ownership_is_wired
    plugin = File.read(File.join(IOS_ROOT, 'Runner/PhoneCalls/OmiPhoneCallsPlugin.swift'), encoding: 'UTF-8')
    assert_includes plugin, 'OmiCallAudioOwnership.isCallActive = active'
    delegate = File.read(File.join(IOS_ROOT, 'Runner/AppDelegate.swift'), encoding: 'UTF-8')
    assert_includes delegate, 'isCallActive: { OmiCallAudioOwnership.isCallActive }'
    assert_includes delegate, 'voiceNoteSession.callEnded()'
    project = File.read(File.join(IOS_ROOT, 'Runner.xcodeproj/project.pbxproj'), encoding: 'UTF-8')
    assert_equal 2, project.scan('OmiVoiceNoteAudioSession.swift in Sources */,').size
  end
end
