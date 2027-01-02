# frozen_string_literal: true

require 'minitest/autorun'
require 'open3'
require 'tmpdir'

class IosWakePolicyTest < Minitest::Test
  IOS_ROOT = File.expand_path('..', __dir__)

  def test_policy_behavior
    Dir.mktmpdir('omi-ios-wake-policy') do |directory|
      binary = File.join(directory, 'ios-wake-policy-test')
      sources = [
        File.join(IOS_ROOT, 'Runner/Ble/OmiBleEnergyPolicy.swift'),
        File.join(__dir__, 'ios_wake_policy_test.swift')
      ]
      output, status = Open3.capture2e('swiftc', '-parse-as-library', *sources, '-o', binary)
      assert status.success?, output
      output, status = Open3.capture2e(binary)
      assert status.success?, output
    end
  end

  def test_audio_frames_stay_on_the_delivery_path
    policy = File.read(File.join(IOS_ROOT, 'Runner/Ble/OmiBleEnergyPolicy.swift'), encoding: 'UTF-8')
    deliver = policy.split('private func deliver').last
    assert_includes deliver, 'send(uuid, stream, batch.values)'
    manager = File.read(File.join(IOS_ROOT, 'Runner/Ble/OmiBleManager.swift'), encoding: 'UTF-8')
    callback = manager.split('func peripheral(_ peripheral: CBPeripheral, didUpdateValueFor').last
    assert_includes callback, 'audioBatches.append'
    # Accounting returns before the batch append. It must not unsubscribe or drop the value.
    assert_operator callback.index('recordAudioPacket'), :<, callback.index('audioBatches.append')
  end

  def test_wake_fixes_are_wired
    capture = File.read(File.join(IOS_ROOT, 'Runner/Ble/OmiBleCaptureSession.swift'), encoding: 'UTF-8')
    assert_includes capture, 'timer.tolerance = 1.0'
    delegate = File.read(File.join(IOS_ROOT, 'Runner/AppDelegate.swift'), encoding: 'UTF-8')
    refute_includes delegate, 'reloadAllTimelines'
    assert_includes delegate, 'OmiWidgetReloadPolicy.shouldWrite'
    assert_includes delegate, 'OmiWidgetReloadPolicy.batteryWidgetKind'
    writer = File.read(File.join(IOS_ROOT, 'Runner/Batch/BaseBatchAudioWriter.swift'))
    assert_includes writer, 'DispatchQueue(label: queueLabel, qos: .utility)'
    drain = File.read(File.join(IOS_ROOT, 'Runner/Limitless/LimitlessFlashDrainEngine.swift'))
    assert_includes drain, 'DispatchQueue(label: "com.omi.limitlessDrain", qos: .utility)'
    assert_includes drain, 'leeway: .seconds(15)'
    recorder = File.read(File.join(IOS_ROOT, 'Runner/RecorderHostApiImpl.swift'))
    assert_includes recorder, 'WatchSessionWakePolicy.shouldPushContext'
    assert_includes recorder, 'suppressWatchTraffic()'
    assert_includes recorder, 'WatchSessionWakePolicy.accountContext'
    assert_includes delegate, 'OmiWidgetReloadPolicy.clearBatteryInfo'
  end
end
