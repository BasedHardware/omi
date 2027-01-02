import { OmiConnection } from '../OmiConnection';

jest.mock('react-native', () => ({ Platform: { OS: 'ios' } }));
jest.mock('react-native-ble-plx', () => ({
  BleManager: jest.fn(() => mockManager),
}));

const mockManager = {
  startDeviceScan: jest.fn(),
  stopDeviceScan: jest.fn(),
  connectToDevice: jest.fn(),
};

beforeEach(() => {
  jest.clearAllMocks();
  jest.useFakeTimers();
});

afterEach(() => {
  jest.useRealTimers();
});

test('replacement ignores old stops, deadlines and queued results', () => {
  const sdk = new OmiConnection();
  const found = jest.fn();
  const device = { id: 'A', name: 'Omi', rssi: -40 };
  const stopA = sdk.scanForDevices(found, 100);
  const stopB = sdk.scanForDevices(found, 200);
  const [first, second] = mockManager.startDeviceScan.mock.calls;
  expect(mockManager.stopDeviceScan).toHaveBeenCalledTimes(1);
  expect(jest.getTimerCount()).toBe(1);

  stopA();
  jest.advanceTimersByTime(100);
  first![2](null, device);
  expect(found).not.toHaveBeenCalled();
  expect(mockManager.stopDeviceScan).toHaveBeenCalledTimes(1);
  second![2](null, device);
  expect(found).toHaveBeenCalledWith(device);

  jest.advanceTimersByTime(100);
  expect(mockManager.stopDeviceScan).toHaveBeenCalledTimes(2);
  stopB();
  second![2](null, device);
  expect(found).toHaveBeenCalledTimes(1);
  expect(mockManager.stopDeviceScan).toHaveBeenCalledTimes(2);
});

test('manual stop clears the deadline and stops only once', () => {
  const stop = new OmiConnection().scanForDevices(jest.fn());
  stop();
  stop();
  expect(jest.getTimerCount()).toBe(0);
  expect(mockManager.stopDeviceScan).toHaveBeenCalledTimes(1);
});

function fakeDevice(id: string) {
  return {
    id,
    discoverAllServicesAndCharacteristics: jest.fn(),
    cancelConnection: jest.fn(),
    listener: { fire: () => {}, remove: jest.fn() },
    onDisconnected(fire: () => void) {
      this.listener = { fire, remove: jest.fn() };
      return this.listener;
    },
  };
}

test.each(['B', 'A'])('reconnect A to %s survives late disconnect and cancel', async (id) => {
  const sdk = new OmiConnection();
  const changes = jest.fn();
  const a = fakeDevice('A');
  const next = id === 'A' ? a : fakeDevice(id);
  mockManager.connectToDevice.mockResolvedValueOnce(a).mockResolvedValueOnce(next);
  await sdk.connect('A', changes);
  const old = a.listener;
  let finish!: () => void;
  const cancellation = new Promise<void>((resolve) => {
    finish = resolve;
  });
  a.cancelConnection.mockReturnValue(cancellation);
  const pending = sdk.disconnect();
  await sdk.connect(id, changes);
  expect(old.remove).toHaveBeenCalledTimes(1);

  old.fire();
  expect(sdk.connectedDeviceId).toBe(id);
  finish();
  await pending;
  expect(sdk.isConnected()).toBe(true);
  expect(sdk.connectedDeviceId).toBe(id);
  expect(changes.mock.calls).toEqual([['A', 'connected'], [id, 'connected']]);

  next.listener.fire();
  next.listener.fire();
  expect(sdk.isConnected()).toBe(false);
  expect(sdk.connectedDeviceId).toBeNull();
  expect(changes).toHaveBeenCalledTimes(3);
  expect(changes).toHaveBeenLastCalledWith(id, 'disconnected');
  expect(next.listener.remove).toHaveBeenCalledTimes(1);
});

test('completed cancellation releases its listener without a native event', async () => {
  const sdk = new OmiConnection();
  const device = fakeDevice('A');
  mockManager.connectToDevice.mockResolvedValueOnce(device);
  await sdk.connect('A');
  await sdk.disconnect();
  expect(sdk.isConnected()).toBe(false);
  expect(sdk.connectedDeviceId).toBeNull();
  expect(device.listener.remove).toHaveBeenCalledTimes(1);
});

test.each([true, false])('failed discovery closes the link (cancel succeeds: %s)', async (cancels) => {
  const sdk = new OmiConnection();
  const changes = jest.fn();
  const device = fakeDevice('A');
  device.discoverAllServicesAndCharacteristics.mockRejectedValueOnce(new Error('discovery failed'));
  device.cancelConnection.mockImplementation(() =>
    cancels ? Promise.resolve() : Promise.reject(new Error('already gone'))
  );
  mockManager.connectToDevice.mockResolvedValue(device);
  expect(await sdk.connect('A', changes)).toBe(false);
  expect(device.cancelConnection).toHaveBeenCalledTimes(1);
  expect(sdk.isConnected()).toBe(false);
  expect(changes).not.toHaveBeenCalled();

  expect(await sdk.connect('A', changes)).toBe(true);
  expect(changes.mock.calls).toEqual([['A', 'connected']]);
});
