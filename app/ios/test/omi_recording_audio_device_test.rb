# frozen_string_literal: true

require 'minitest/autorun'
require 'open3'
require 'tmpdir'

# The phone-call VoiceProcessingIO unit must be torn down when the call ends and on
# every setup failure; otherwise the callbacks' retain of the device keeps it armed.
class OmiRecordingAudioDeviceTest < Minitest::Test
  IOS = File.expand_path('..', __dir__)
  DEVICE = File.join(IOS, 'Runner/PhoneCalls/OmiRecordingAudioDevice.swift')
  PLUGIN = File.join(IOS, 'Runner/PhoneCalls/OmiPhoneCallsPlugin.swift')

  def run_command(*command)
    stdout, stderr, status = Open3.capture3(*command)
    assert status.success?, "command failed:\n#{stdout}\n#{stderr}"
    stdout
  end

  def test_actual_device_releases_its_unit_and_self_retain
    Dir.mktmpdir('omi-recording-audio-device') do |directory|
      cache = File.join(directory, 'module-cache')
      run_command('swiftc', '-swift-version', '5', '-parse-as-library', '-emit-library', '-emit-module',
                  '-module-name', 'TwilioVoice', '-module-cache-path', cache,
                  File.join(__dir__, 'fixtures/twilio_voice_audio_device.swift'),
                  '-emit-module-path', File.join(directory, 'TwilioVoice.swiftmodule'),
                  '-o', File.join(directory, 'libTwilioVoice.dylib'))
      binary = File.join(directory, 'device-test')
      run_command('swiftc', '-swift-version', '5', '-parse-as-library', '-module-cache-path', cache,
                  '-I', directory, '-L', directory, '-lTwilioVoice', '-Xlinker', '-rpath', '-Xlinker', directory,
                  DEVICE, File.join(IOS, 'Runner/PhoneCalls/OmiAudioLock.swift'),
                  File.join(__dir__, 'omi_recording_audio_device_test.swift'), '-o', binary)
      assert_includes run_command(binary), 'audio device released'
    end
  end

  def test_every_setup_failure_after_creation_disposes_the_unit
    source = File.read(DEVICE, encoding: 'UTF-8')
    setup = source[/_audioUnit = unit\n(.*?)audio unit setup complete/m, 1]
    refute_nil setup
    failures = setup.scan(/guard status == noErr else \{(.*?)\n        \}/m).flatten
    assert_equal 8, failures.size
    failures.each { |body| assert_match(/disposeAudioUnit\(\)\s+return false/, body) }
  end

  def test_refcon_is_released_only_after_the_unit_is_disposed
    source = File.read(DEVICE, encoding: 'UTF-8')
    dispose = source[/private func disposeAudioUnit\(\) \{(.*?)\n    \}/m, 1]
    refute_nil dispose
    order = %w[AudioOutputUnitStop AudioComponentInstanceDispose cleanupCallbacks].map { |call| dispose.index(call) }
    assert order.none?(&:nil?), dispose
    assert_equal order.sort, order
  end

  def test_call_end_and_session_deactivation_stop_the_device
    plugin = File.read(PLUGIN, encoding: 'UTF-8')
    cleanup = plugin[/fileprivate func cleanup\(\) \{(.*?)\n    \}/m, 1]
    assert_includes cleanup, 'audioDevice.teardown()'
    deactivated = plugin[/onAudioSessionDeactivated = \{(.*?)\n        \}/m, 1]
    assert_includes deactivated, 'audioDevice.stop()'
  end
end
