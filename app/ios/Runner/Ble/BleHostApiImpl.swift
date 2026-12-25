import Flutter

/// Bridges Pigeon BleHostApi calls to OmiBleManager.
final class BleHostApiImpl: BleHostApi {
    private let bleManager: OmiBleManager

    init(bleManager: OmiBleManager) {
        self.bleManager = bleManager
    }

    func startScan(timeout timeoutSeconds: Int64, serviceUuids: [String]) throws {
        bleManager.startScan(timeout: Int(timeoutSeconds), serviceUuids: serviceUuids)
    }

    func stopScan() throws {
        bleManager.stopScan()
    }

    func manageDevice(uuid: String, requiresBond: Bool) throws {
        bleManager.connectPeripheral(uuid: uuid)
    }

    func configureSavedReconnect(uuid: String, enabled: Bool) throws {
        bleManager.configureSavedReconnect(uuid: uuid, enabled: enabled)
    }

    func unmanageDevice(uuid: String) throws {
        bleManager.disconnectPeripheral(uuid: uuid)
    }

    func requestBond(uuid: String, completion: @escaping (Result<Bool, Error>) -> Void) {
        // iOS bonds at the OS level when an encrypted characteristic is first
        // used, so this proves nothing about the link: Dart's secure-link gate
        // awaits a successful encrypted read instead.
        completion(.success(true))
    }

    func readCharacteristic(
        peripheralUuid: String,
        serviceUuid: String,
        characteristicUuid: String,
        completion: @escaping (Result<FlutterStandardTypedData, Error>) -> Void
    ) {
        bleManager.readCharacteristic(
            peripheralUuid: peripheralUuid,
            serviceUuid: serviceUuid,
            characteristicUuid: characteristicUuid,
            completion: completion
        )
    }

    func writeCharacteristic(
        peripheralUuid: String,
        serviceUuid: String,
        characteristicUuid: String,
        data: FlutterStandardTypedData,
        completion: @escaping (Result<Void, Error>) -> Void
    ) {
        bleManager.writeCharacteristic(
            peripheralUuid: peripheralUuid,
            serviceUuid: serviceUuid,
            characteristicUuid: characteristicUuid,
            data: data,
            completion: completion
        )
    }

    func subscribeCharacteristic(peripheralUuid: String, serviceUuid: String, characteristicUuid: String,
                                 completion: @escaping (Result<Void, Error>) -> Void) {
        bleManager.subscribeCharacteristic(peripheralUuid: peripheralUuid, serviceUuid: serviceUuid, characteristicUuid: characteristicUuid, completion: completion)
    }

    func setCaptureAuthorized(uuid: String, authorized: Bool) throws {
        bleManager.setCaptureAuthorized(uuid: uuid, authorized: authorized)
    }

    func unsubscribeCharacteristic(peripheralUuid: String, serviceUuid: String, characteristicUuid: String) throws {
        bleManager.unsubscribeCharacteristic(peripheralUuid: peripheralUuid, serviceUuid: serviceUuid, characteristicUuid: characteristicUuid)
    }

    func getBluetoothState() throws -> String {
        return bleManager.getBluetoothState()
    }

    func enableBluetooth(completion: @escaping (Result<Bool, Error>) -> Void) {
        // iOS can't enable Bluetooth programmatically — the OS prompts the user.
        // Report the current power state so Dart can react accordingly.
        completion(.success(bleManager.getBluetoothState() == "on"))
    }

    func isPeripheralConnected(uuid: String) throws -> Bool {
        return bleManager.isPeripheralConnected(uuid: uuid)
    }

    // ── Diagnostics ──

    func startRssiStreaming(uuid: String) throws {
        bleManager.setRssiStreamingEnabled(true, uuid: uuid)
    }

    func stopRssiStreaming(uuid: String) throws {
        bleManager.setRssiStreamingEnabled(false, uuid: uuid)
    }

    func getDeviceDiagnostics(uuid: String, completion: @escaping (Result<BleDeviceDiagnostics, Error>) -> Void) {
        completion(.success(bleManager.getDeviceDiagnostics(uuid: uuid)))
    }

    func getExtendedDeviceDiagnostics(uuid: String, completion: @escaping (Result<String, Error>) -> Void) {
        bleManager.getExtendedDeviceDiagnostics(uuid: uuid, completion: completion)
    }

    func getBatteryHistory(uuid: String, completion: @escaping (Result<[BleBatteryPoint], Error>) -> Void) {
        completion(.success(bleManager.getBatteryHistory(uuid: uuid)))
    }

    func hasCompanionDeviceAssociation() throws -> Bool {
        return true // iOS uses state restoration
    }

    func requestCompanionDeviceAssociation(deviceAddress: String, completion: @escaping (Result<String, Error>) -> Void) {
        // No-op on iOS — state restoration handles background reconnection
        completion(.success(""))
    }
}
