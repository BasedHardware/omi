import Combine
import CoreBluetooth
import XCTest

@testable import Omi_Computer

private final class Box<T>: @unchecked Sendable {
  var value: T
  init(_ value: T) { self.value = value }
}

@MainActor
final class DeviceProviderTests: XCTestCase {
  func testOmiServiceTakesPrecedenceOverShortIdAndCustomName() {
    let omiAdvertisement = [CBAdvertisementDataServiceUUIDsKey: [DeviceUUIDs.Omi.mainService]]
    for name in ["Omi", "Omi BEEF", "My Pendant"] {
      XCTAssertEqual(BtDevice.detectDeviceType(peripheralName: name, advertisementData: omiAdvertisement), .omi)
    }
    XCTAssertEqual(BtDevice.detectDeviceType(peripheralName: "Bee", advertisementData: [:]), .bee)
  }

  func testOmiDiscoveryUsesNonemptyAdvertisedName() {
    XCTAssertEqual(BtDevice.discoveredName(advertised: "Omi BEEF", cached: "Omi", type: .omi), "Omi BEEF")
    XCTAssertEqual(BtDevice.discoveredName(advertised: "", cached: "My Pendant", type: .omi), "My Pendant")
    XCTAssertEqual(BtDevice.discoveredName(advertised: nil, cached: nil, type: .omi), DeviceType.omi.displayName)
  }

  private var defaultsToRemove: [UserDefaults] = []

  override func tearDown() async throws {
    AnalyticsManager.shared.setDevicePairingTelemetryCaptureForTests(nil)
    AnalyticsManager.shared.setDeviceConnectionTelemetryCaptureForTests(nil)
    for defaults in defaultsToRemove {
      removeDefaults(defaults)
    }
    defaultsToRemove = []
  }

  func testLoadsPersistedPairedDeviceFromInjectedDefaults() {
    let defaults = makeDefaults()
    defaults.set(testDevice.id, forKey: .pairedDeviceId)
    defaults.set(testDevice.name, forKey: .pairedDeviceName)
    defaults.set(testDevice.type.rawValue, forKey: .pairedDeviceType)
    defer { removeDefaults(defaults) }

    let provider = makeProvider(defaults: defaults)

    XCTAssertEqual(provider.pairedDevice, testDevice)
  }

  func testConnectPersistsPairedDeviceToInjectedDefaults() async {
    let defaults = makeDefaults()
    defer { removeDefaults(defaults) }
    let provider = makeProvider(defaults: defaults)

    await provider.connect(to: testDevice)

    XCTAssertTrue(provider.isConnected)
    XCTAssertEqual(provider.connectedDevice, testDevice)
    XCTAssertEqual(provider.pairedDevice, testDevice)
    XCTAssertEqual(defaults.string(forKey: .pairedDeviceId), testDevice.id)
    XCTAssertEqual(defaults.string(forKey: .pairedDeviceName), testDevice.name)
    XCTAssertEqual(defaults.string(forKey: .pairedDeviceType), testDevice.type.rawValue)
  }

  func testFirstSuccessfulPairEmitsOnceAndReconnectOnlyRefreshesPersonProperties() async {
    let defaults = makeDefaults()
    defer { removeDefaults(defaults) }
    var capturedEvents: [String] = []
    var capturedEventProperties: [[String: Any]] = []
    var capturedUserProperties: [[String: Any]] = []
    AnalyticsManager.shared.setDevicePairingTelemetryCaptureForTests {
      event, eventProperties, userProperties in
      if let event {
        capturedEvents.append(event)
        capturedEventProperties.append(eventProperties)
      }
      capturedUserProperties.append(userProperties)
    }
    let provider = makeProvider(defaults: defaults)

    await provider.connect(to: testDevice)
    await provider.disconnect()
    await provider.connect(to: testDevice)

    XCTAssertEqual(capturedEvents, ["Device Paired"])
    XCTAssertEqual(capturedEventProperties[0]["device_vendor"] as? String, "omi")
    XCTAssertEqual(capturedEventProperties[0]["device_type"] as? String, "omi")
    XCTAssertEqual(capturedEventProperties[0]["model"] as? String, "omi")
    XCTAssertEqual(capturedEventProperties[0]["is_first_pair"] as? Bool, true)
    XCTAssertEqual(capturedUserProperties.count, 2)
    XCTAssertEqual(capturedUserProperties[0]["has_paired_device"] as? Bool, true)
    XCTAssertEqual(capturedUserProperties[0]["paired_device_type"] as? String, "omi")
    XCTAssertEqual(capturedUserProperties[0]["device_vendor"] as? String, "omi")
    XCTAssertNotNil(capturedUserProperties[0]["first_paired_at"] as? String)
    XCTAssertEqual(
      capturedUserProperties[1]["first_paired_at"] as? String,
      capturedUserProperties[0]["first_paired_at"] as? String
    )
  }

  func testPersistedPairReconnectDoesNotEmitDevicePaired() async {
    let defaults = makeDefaults()
    defaults.set(testDevice.id, forKey: .pairedDeviceId)
    defaults.set(testDevice.name, forKey: .pairedDeviceName)
    defaults.set(testDevice.type.rawValue, forKey: .pairedDeviceType)
    defer { removeDefaults(defaults) }
    var capturedEventNames: [String] = []
    var latestUserProperties: [String: Any] = [:]
    AnalyticsManager.shared.setDevicePairingTelemetryCaptureForTests {
      event, _, userProperties in
      if let event {
        capturedEventNames.append(event)
      }
      latestUserProperties = userProperties
    }
    let provider = makeProvider(defaults: defaults, autoReconnectEnabled: true)

    provider.startReconnecting()
    await waitUntil { provider.isConnected }
    provider.stopReconnecting()

    XCTAssertEqual(capturedEventNames, [])
    XCTAssertEqual(latestUserProperties["has_paired_device"] as? Bool, true)
    XCTAssertEqual(latestUserProperties["paired_device_type"] as? String, "omi")
    XCTAssertEqual(latestUserProperties["device_vendor"] as? String, "omi")
  }

  func testFailedConnectionCleansUpTransientStateAndDoesNotPersistPairing() async {
    let defaults = makeDefaults()
    defer { removeDefaults(defaults) }
    let provider = DeviceProvider(
      bluetoothManager: FakeDeviceBluetoothManager(state: .poweredOn),
      userDefaults: defaults,
      notificationCenter: NotificationCenter(),
      connectionFactory: { device, generation in
        FakeDeviceConnection(
          device: device,
          sessionGeneration: generation,
          connectError: DeviceTransportError.connectionFailed("boom")
        )
      },
      storageDataChecker: { nil },
      autoReconnectEnabled: false
    )

    await provider.connect(to: testDevice)

    XCTAssertFalse(provider.isConnecting)
    XCTAssertFalse(provider.isConnected)
    XCTAssertNil(provider.connectedDevice)
    XCTAssertNil(provider.activeConnection)
    XCTAssertNil(provider.pairedDevice)
    XCTAssertNil(defaults.string(forKey: .pairedDeviceId))
    XCTAssertEqual(provider.errorMessage, "Failed to connect: Connection failed: boom")
  }

  func testStartDiscoveryDoesNotScanWhenBluetoothIsNotPoweredOn() {
    let bluetooth = FakeDeviceBluetoothManager(state: .poweredOff)
    let provider = makeProvider(bluetooth: bluetooth)

    provider.startDiscovery(timeout: 1.0)

    XCTAssertEqual(bluetooth.prepareForStateUpdatesCallCount, 1)
    XCTAssertEqual(bluetooth.startScanningTimeouts, [])
    XCTAssertFalse(provider.isScanning)
    XCTAssertEqual(provider.errorMessage, "Bluetooth is not available")
  }

  func testStartDiscoveryScansWhenBluetoothIsPoweredOn() {
    let bluetooth = FakeDeviceBluetoothManager(state: .poweredOn)
    let provider = makeProvider(bluetooth: bluetooth)

    provider.startDiscovery(timeout: 1.5)

    XCTAssertEqual(bluetooth.prepareForStateUpdatesCallCount, 1)
    XCTAssertEqual(bluetooth.startScanningTimeouts, [1.5])
    XCTAssertNil(provider.errorMessage)
  }

  func testUnexpectedDisconnectFromActiveSessionClearsPresentationButKeepsPairing() async throws {
    var connection: FakeDeviceConnection?
    let provider = DeviceProvider(
      bluetoothManager: FakeDeviceBluetoothManager(state: .poweredOn),
      userDefaults: makeDefaults(),
      notificationCenter: NotificationCenter(),
      connectionFactory: { device, generation in
        let created = FakeDeviceConnection(device: device, sessionGeneration: generation)
        connection = created
        return created
      },
      storageDataChecker: { nil },
      autoReconnectEnabled: false
    )

    await provider.connect(to: testDevice)
    XCTAssertTrue(provider.isConnected)

    let activeConnection = try XCTUnwrap(connection)
    activeConnection.delegate?.deviceConnection(
      activeConnection,
      didDisconnectUnexpectedly: testDevice
    )

    XCTAssertFalse(provider.isConnected)
    XCTAssertNil(provider.connectedDevice)
    XCTAssertNil(provider.activeConnection)
    XCTAssertEqual(provider.batteryLevel, -1)
    XCTAssertFalse(provider.isDeviceStorageSupported)
    XCTAssertEqual(provider.pairedDevice, testDevice)
  }

  func testUnexpectedDisconnectArmsReconnectNotification() async throws {
    var connection: FakeDeviceConnection?
    let provider = DeviceProvider(
      bluetoothManager: FakeDeviceBluetoothManager(state: .poweredOn),
      userDefaults: makeDefaults(),
      notificationCenter: NotificationCenter(),
      connectionFactory: { device, generation in
        let created = FakeDeviceConnection(device: device, sessionGeneration: generation)
        connection = created
        return created
      },
      storageDataChecker: { nil },
      autoReconnectEnabled: false
    )

    await provider.connect(to: testDevice)
    let activeConnection = try XCTUnwrap(connection)
    activeConnection.delegate?.deviceConnection(
      activeConnection, didDisconnectUnexpectedly: testDevice)

    XCTAssertTrue(
      provider.hasScheduledDisconnectNotification,
      "An unexpected disconnect should arm the reconnect prompt")
  }

  func testUnpairCancelsAndDoesNotArmReconnectNotification() async throws {
    var connection: FakeDeviceConnection?
    let provider = DeviceProvider(
      bluetoothManager: FakeDeviceBluetoothManager(state: .poweredOn),
      userDefaults: makeDefaults(),
      notificationCenter: NotificationCenter(),
      connectionFactory: { device, generation in
        let created = FakeDeviceConnection(device: device, sessionGeneration: generation)
        connection = created
        return created
      },
      storageDataChecker: { nil },
      autoReconnectEnabled: false
    )

    await provider.connect(to: testDevice)
    // Simulate a drop that arms the "please reconnect" prompt...
    let activeConnection = try XCTUnwrap(connection)
    activeConnection.delegate?.deviceConnection(
      activeConnection, didDisconnectUnexpectedly: testDevice)
    XCTAssertTrue(provider.hasScheduledDisconnectNotification)

    // ...then an intentional unpair must cancel it and not schedule a new one.
    await provider.unpair()

    XCTAssertFalse(
      provider.hasScheduledDisconnectNotification,
      "Intentional unpair must not tell the user to reconnect a device they removed")
    XCTAssertNil(provider.pairedDevice)
  }

  func testLateDisconnectFromSupersededSessionDoesNotClearReplacement() async {
    var connections: [FakeDeviceConnection] = []
    let provider = DeviceProvider(
      bluetoothManager: FakeDeviceBluetoothManager(state: .poweredOn),
      userDefaults: makeDefaults(),
      notificationCenter: NotificationCenter(),
      connectionFactory: { device, generation in
        let created = FakeDeviceConnection(device: device, sessionGeneration: generation)
        connections.append(created)
        return created
      },
      storageDataChecker: { nil },
      autoReconnectEnabled: false
    )

    await provider.connect(to: testDevice)
    XCTAssertTrue(provider.isConnected)
    let firstConnection = connections[0]

    await provider.disconnect()
    await provider.connect(to: testDevice)
    XCTAssertTrue(provider.isConnected)

    firstConnection.delegate?.deviceConnection(
      firstConnection,
      didDisconnectUnexpectedly: testDevice
    )

    XCTAssertTrue(provider.isConnected)
    XCTAssertEqual(provider.connectedDevice, testDevice)
    XCTAssertNotNil(provider.activeConnection)
    XCTAssertEqual(provider.pairedDevice, testDevice)
    XCTAssertEqual(provider.batteryLevel, 82)
  }

  func testConnectReflectsBatteryAndStorageSupport() async {
    let defaults = makeDefaults()
    defer { removeDefaults(defaults) }
    let provider = DeviceProvider(
      bluetoothManager: FakeDeviceBluetoothManager(state: .poweredOn),
      userDefaults: defaults,
      notificationCenter: NotificationCenter(),
      connectionFactory: { device, generation in
        FakeDeviceConnection(
          device: device,
          sessionGeneration: generation,
          batteryLevel: 25,
          storageList: [8_000]
        )
      },
      storageDataChecker: { nil },
      autoReconnectEnabled: false
    )

    await provider.connect(to: testDevice)

    XCTAssertTrue(provider.isConnected)
    XCTAssertEqual(provider.batteryLevel, 25)
    XCTAssertTrue(provider.isDeviceStorageSupported)
  }

  func testStorageSyncNotificationUsesInjectedNotificationCenter() async {
    let defaults = makeDefaults()
    defer { removeDefaults(defaults) }
    let notificationCenter = NotificationCenter()
    let observedBytesToSync = Box<Int?>(nil)
    let observer = notificationCenter.addObserver(
      forName: .storageSyncAvailable,
      object: nil,
      queue: nil
    ) { notification in
      observedBytesToSync.value = notification.userInfo?["bytesToSync"] as? Int
    }
    defer { notificationCenter.removeObserver(observer) }

    let provider = DeviceProvider(
      bluetoothManager: FakeDeviceBluetoothManager(state: .poweredOn),
      userDefaults: defaults,
      notificationCenter: notificationCenter,
      connectionFactory: { device, generation in
        FakeDeviceConnection(
          device: device,
          sessionGeneration: generation,
          batteryLevel: 25,
          storageList: [8_000]
        )
      },
      storageDataChecker: { (2_000_000, 1_000_000) },
      autoReconnectEnabled: false
    )

    await provider.connect(to: testDevice)

    XCTAssertEqual(observedBytesToSync.value, 1_000_000)
  }

  func testFirmwareUpdateInProgressStateCanBeToggled() {
    let provider = makeProvider(autoReconnectEnabled: false)

    provider.setFirmwareUpdateInProgress(true)
    XCTAssertTrue(provider.isFirmwareUpdateInProgress)

    provider.setFirmwareUpdateInProgress(false)
    XCTAssertFalse(provider.isFirmwareUpdateInProgress)
  }

  func testStartReconnectingAttemptsPersistedPairingImmediately() async {
    let defaults = makeDefaults()
    defaults.set(testDevice.id, forKey: .pairedDeviceId)
    defaults.set(testDevice.name, forKey: .pairedDeviceName)
    defaults.set(testDevice.type.rawValue, forKey: .pairedDeviceType)
    defer { removeDefaults(defaults) }
    var attemptedDevices: [BtDevice] = []
    let provider = DeviceProvider(
      bluetoothManager: FakeDeviceBluetoothManager(state: .poweredOn),
      userDefaults: defaults,
      notificationCenter: NotificationCenter(),
      connectionFactory: { device, generation in
        attemptedDevices.append(device)
        return FakeDeviceConnection(device: device, sessionGeneration: generation)
      },
      storageDataChecker: { nil },
      autoReconnectEnabled: true
    )

    provider.startReconnecting()
    await waitUntil { provider.isConnected }
    provider.stopReconnecting()

    XCTAssertEqual(attemptedDevices, [testDevice])
    XCTAssertTrue(provider.isConnected)
    XCTAssertEqual(provider.connectedDevice, testDevice)
  }

  func testStartReconnectingWithoutPairingDoesNotAttemptConnection() async {
    let defaults = makeDefaults()
    defer { removeDefaults(defaults) }
    var connectionFactoryCallCount = 0
    let provider = DeviceProvider(
      bluetoothManager: FakeDeviceBluetoothManager(state: .poweredOn),
      userDefaults: defaults,
      notificationCenter: NotificationCenter(),
      connectionFactory: { device, generation in
        connectionFactoryCallCount += 1
        return FakeDeviceConnection(device: device, sessionGeneration: generation)
      },
      storageDataChecker: { nil },
      autoReconnectEnabled: true
    )

    provider.startReconnecting()
    await drainMainQueue()

    XCTAssertEqual(connectionFactoryCallCount, 0)
    XCTAssertFalse(provider.isConnected)
  }

  func testDisconnectAndUnpairEmitDeviceDisconnectedOnce() async {
    let defaults = makeDefaults()
    defer { removeDefaults(defaults) }
    var events: [String] = []
    AnalyticsManager.shared.setDeviceConnectionTelemetryCaptureForTests { events.append($0) }
    let provider = makeProvider(defaults: defaults)

    await provider.connect(to: testDevice)
    await provider.disconnect()
    XCTAssertEqual(events, ["Device Connected", "Device Disconnected"])

    events.removeAll()
    await provider.connect(to: testDevice)
    await provider.unpair()
    XCTAssertEqual(events, ["Device Connected", "Device Disconnected"])

    events.removeAll()
    await provider.unpair()
    XCTAssertEqual(events, [], "Unpair of a disconnected device must not emit Device Disconnected")
  }

  func testUnpairDisconnectsAndClearsPersistedPairing() async {
    let defaults = makeDefaults()
    defer { removeDefaults(defaults) }
    var connection: FakeDeviceConnection?
    let provider = DeviceProvider(
      bluetoothManager: FakeDeviceBluetoothManager(state: .poweredOn),
      userDefaults: defaults,
      notificationCenter: NotificationCenter(),
      connectionFactory: { device, generation in
        let newConnection = FakeDeviceConnection(
          device: device,
          sessionGeneration: generation
        )
        connection = newConnection
        return newConnection
      },
      storageDataChecker: { nil },
      autoReconnectEnabled: false
    )

    await provider.connect(to: testDevice)
    await provider.unpair()

    XCTAssertEqual(connection?.unpairCallCount, 1)
    XCTAssertFalse(provider.isConnected)
    XCTAssertNil(provider.connectedDevice)
    XCTAssertNil(provider.pairedDevice)
    XCTAssertNil(defaults.string(forKey: .pairedDeviceId))
    XCTAssertNil(defaults.string(forKey: .pairedDeviceName))
    XCTAssertNil(defaults.string(forKey: .pairedDeviceType))
  }

  private var testDevice: BtDevice {
    BtDevice(
      id: "11111111-2222-3333-4444-555555555555",
      name: "Test Omi",
      type: .omi,
      rssi: -45
    )
  }

  private func makeProvider(
    bluetooth: FakeDeviceBluetoothManager? = nil,
    defaults: UserDefaults? = nil,
    notificationCenter: NotificationCenter = NotificationCenter(),
    autoReconnectEnabled: Bool = false
  ) -> DeviceProvider {
    DeviceProvider(
      bluetoothManager: bluetooth ?? FakeDeviceBluetoothManager(state: .poweredOn),
      userDefaults: defaults ?? makeDefaults(),
      notificationCenter: notificationCenter,
      connectionFactory: { device, generation in
        FakeDeviceConnection(device: device, sessionGeneration: generation)
      },
      storageDataChecker: { nil },
      autoReconnectEnabled: autoReconnectEnabled
    )
  }

  private func makeDefaults() -> UserDefaults {
    let suiteName = "DeviceProviderTests.\(UUID().uuidString)"
    let defaults = UserDefaults(suiteName: suiteName)!
    defaults.set(suiteName, forKey: "__testSuiteName")
    defaultsToRemove.append(defaults)
    return defaults
  }

  private func removeDefaults(_ defaults: UserDefaults) {
    guard let suiteName = defaults.string(forKey: "__testSuiteName") else {
      return
    }
    defaults.removePersistentDomain(forName: suiteName)
  }

  private func drainMainQueue() async {
    await Task.yield()
    await Task.yield()
  }

  private func waitUntil(
    _ predicate: @MainActor () -> Bool,
    file: StaticString = #filePath,
    line: UInt = #line
  ) async {
    for _ in 0..<100 {
      if predicate() {
        return
      }
      await Task.yield()
    }
    XCTFail("Timed out waiting for condition", file: file, line: line)
  }
}

@MainActor
private final class FakeDeviceBluetoothManager: DeviceBluetoothManaging {
  private let bluetoothStateSubject: CurrentValueSubject<CBManagerState, Never>
  private let isScanningSubject: CurrentValueSubject<Bool, Never>
  private let discoveredDevicesSubject: CurrentValueSubject<[BtDevice], Never>
  private let centralEventSubject = PassthroughSubject<BluetoothCentralEvent, Never>()

  var prepareForStateUpdatesCallCount = 0
  var startScanningTimeouts: [TimeInterval] = []
  var stopScanningCallCount = 0

  init(
    state: CBManagerState,
    isScanning: Bool = false,
    discoveredDevices: [BtDevice] = []
  ) {
    bluetoothStateSubject = CurrentValueSubject(state)
    isScanningSubject = CurrentValueSubject(isScanning)
    discoveredDevicesSubject = CurrentValueSubject(discoveredDevices)
  }

  var currentBluetoothState: CBManagerState { bluetoothStateSubject.value }
  var currentIsScanning: Bool { isScanningSubject.value }
  var currentDiscoveredDevices: [BtDevice] { discoveredDevicesSubject.value }
  var bluetoothStatePublisher: AnyPublisher<CBManagerState, Never> {
    bluetoothStateSubject.eraseToAnyPublisher()
  }
  var isScanningPublisher: AnyPublisher<Bool, Never> {
    isScanningSubject.eraseToAnyPublisher()
  }
  var discoveredDevicesPublisher: AnyPublisher<[BtDevice], Never> {
    discoveredDevicesSubject.eraseToAnyPublisher()
  }
  var centralEventPublisher: AnyPublisher<BluetoothCentralEvent, Never> {
    centralEventSubject.eraseToAnyPublisher()
  }

  func prepareForStateUpdates() {
    prepareForStateUpdatesCallCount += 1
  }

  func startScanning(timeout: TimeInterval) {
    startScanningTimeouts.append(timeout)
    isScanningSubject.send(true)
  }

  func stopScanning() {
    stopScanningCallCount += 1
    isScanningSubject.send(false)
  }
}

private final class FakeDeviceConnection: BaseDeviceConnection {
  private let batteryLevel: Int
  private let storageList: [Int32]
  var unpairCallCount = 0

  init(
    device: BtDevice,
    sessionGeneration: UInt64,
    connectError: Error? = nil,
    batteryLevel: Int = 82,
    storageList: [Int32] = []
  ) {
    self.batteryLevel = batteryLevel
    self.storageList = storageList
    super.init(
      device: device,
      transport: FakeDeviceTransport(
        deviceId: device.id,
        sessionGeneration: sessionGeneration,
        connectError: connectError
      )
    )
  }

  override func performDeviceUnpair() async {
    unpairCallCount += 1
  }

  override func getBatteryLevel() async -> Int {
    batteryLevel
  }

  override func getBatteryLevelStream() -> AsyncThrowingStream<Int, Error> {
    AsyncThrowingStream { continuation in
      continuation.finish()
    }
  }

  override func getStorageList() async -> [Int32] {
    storageList
  }
}

private final class FakeDeviceTransport: DeviceTransport {
  let deviceId: String
  let sessionGeneration: UInt64
  private(set) var state: DeviceTransportState = .disconnected
  private let connectionStateSubject = PassthroughSubject<DeviceTransportState, Never>()
  private let connectError: Error?

  init(deviceId: String, sessionGeneration: UInt64, connectError: Error?) {
    self.deviceId = deviceId
    self.sessionGeneration = sessionGeneration
    self.connectError = connectError
  }

  var connectionStatePublisher: AnyPublisher<DeviceTransportState, Never> {
    connectionStateSubject.eraseToAnyPublisher()
  }

  func connect() async throws {
    if let connectError { throw connectError }
    state = .connected
    connectionStateSubject.send(.connected)
  }

  func disconnect() async {
    state = .disconnected
    connectionStateSubject.send(.disconnected)
  }

  func isConnected() async -> Bool {
    state == .connected
  }

  func ping() async -> Bool {
    true
  }

  func getCharacteristicStream(
    serviceUUID: CBUUID,
    characteristicUUID: CBUUID
  ) -> AsyncThrowingStream<Data, Error> {
    AsyncThrowingStream { continuation in
      continuation.finish()
    }
  }

  func readCharacteristic(
    serviceUUID: CBUUID,
    characteristicUUID: CBUUID
  ) async throws -> Data {
    Data()
  }

  func writeCharacteristic(
    data: Data,
    serviceUUID: CBUUID,
    characteristicUUID: CBUUID,
    withResponse: Bool
  ) async throws {}

  func dispose() async {}
}
