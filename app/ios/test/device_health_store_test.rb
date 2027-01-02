require 'minitest/autorun'
require 'tmpdir'
require 'open3'
class DeviceHealthStoreTest < Minitest::Test
  def test_persisted_session_restart_consent_and_sign_out
    Dir.mktmpdir('device-health-store') do |dir|
      root = File.expand_path('..', __dir__)
      binary = File.join(dir, 'test')
      output, status = Open3.capture2e('swiftc', File.join(root, 'Runner/SafeFoundationSinks.swift'), File.join(root, 'Runner/Ble/OmiDeviceHealthStore.swift'), File.join(root, 'Runner/Ble/OmiBleEnergyPolicy.swift'), File.join(__dir__, 'device_health_store_test.swift'), '-o', binary)
      assert status.success?, output
      output, status = Open3.capture2e(binary)
      assert status.success?, output
    end
  end
  def test_manual_and_callback_persistence_precedes_cleanup
    root = File.expand_path('..', __dir__)
    source = File.read(File.join(root, 'Runner/Ble/OmiBleManager.swift'))
    manual = source.split('func disconnectPeripheral(uuid: String) {').last.split('func disconnectAllPeripherals').first
    assert_operator manual.index('persistDisconnectEvent'), :<, manual.index('setCaptureAuthorized')
    callback = source.split('didDisconnectPeripheral peripheral: CBPeripheral, error: Error?) {').last.split('func peripheral(').first
    assert_operator callback.index('persistDisconnectEvent'), :<, callback.index('cleanupPeripheral')
  end

  def test_manager_uses_the_store_queue_for_reconnect_and_retirement
    source = File.read(File.expand_path('../Runner/Ble/OmiBleManager.swift', __dir__))
    assert_includes source, 'var batteryHistoryQueue: DispatchQueue { healthStore.diagnosticsQueue }'
    connect = source.split('didConnect peripheral: CBPeripheral) {').fetch(1).split(/^    }/).first
    assert_match(/healthStore\.enqueueConnection.*?backfillTimeToReconnect.*?marker: marker/m, connect)
    refute_match(/UserDefaults|SafeDefaults|healthStore\.recordConnected|\.sync\b/, connect)
    policy = source.split('func setDeviceHealthPolicy(').fetch(1).split(/^    }/).first
    assert_match(/batteryHistoryQueue\.async .*?healthStore\.setPolicy.*?eraseHistories\(\).*?DispatchQueue\.main\.async.*?completion\(\)/m, policy)
    refute_match(/batteryHistoryQueue\.sync/, source)
    %w[getDeviceDiagnostics getBatteryHistory].each do |name|
      reader = source.split("func #{name}(").fetch(1).split(/^    }/).first
      assert_match(/batteryHistoryQueue\.async.*?DispatchQueue\.main\.async.*?diagnosticsGeneration == generation/m, reader)
    end
    assert_includes policy, 'everConnected.removeAll()'
  end
end
