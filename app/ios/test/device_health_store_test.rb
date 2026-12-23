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

  def test_reconnect_backfill_and_policy_retirement_share_the_serial_diagnostics_queue
    root = File.expand_path('..', __dir__)
    source = File.read(File.join(root, 'Runner/Ble/OmiBleManager.swift'))
    did_connect = source.split('func centralManager(_ central: CBCentralManager, didConnect peripheral: CBPeripheral) {').last
      .split('func centralManager(_ central: CBCentralManager, didFailToConnect').first
    transaction = did_connect.split('healthStore.diagnosticsQueue.async { [self] in').last
    refute_nil transaction
    assert_includes transaction, 'let hadConnection = healthStore.connectedBefore(uuid)'
    assert_operator transaction.index('let hadConnection = healthStore.connectedBefore(uuid)'), :<,
      transaction.index('if hadConnection')
    refute_includes did_connect.split('healthStore.diagnosticsQueue.async { [self] in').first,
      'let hadConnection = hasEverConnected(uuid)'
    assert_operator transaction.index('backfillTimeToReconnectOnDiagnosticsQueue'), :<,
      transaction.index('healthStore.recordConnected(uuid)')
    assert_operator transaction.index('healthStore.recordConnected(uuid)'), :<,
      transaction.index('healthStore.start(uuid, at: connectionStartedAt)')

    policy = source.split('func setDeviceHealthPolicy(enabled: Bool, epoch: Int64, retire: Bool) {').last
      .split('static let restoreIdentifier').first
    assert_operator policy.index('healthStore.diagnosticsQueue.async'), :<, policy.index('healthStore.setPolicy')
    refute_includes source, 'batteryHistoryQueue'
  end
end
