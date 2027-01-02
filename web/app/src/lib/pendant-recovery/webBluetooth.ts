// Thin Chrome Web Bluetooth + IndexedDB adapters for /pendant-recovery.
// Uses minimal local Web Bluetooth typings so no extra @types dependency is needed.

import { openDB, IDBPDatabase } from 'idb';
import {
  assertReadOnlyCommand,
  BATTERY_LEVEL_CHAR_UUID,
  BATTERY_SERVICE_UUID,
  DEVICE_INFO_SERVICE_UUID,
  FIRMWARE_REVISION_CHAR_UUID,
  MODEL_NUMBER_CHAR_UUID,
  OMI_AUDIO_SERVICE_UUID,
  SERIAL_NUMBER_CHAR_UUID,
  STORAGE_CONTROL_CHAR_UUID,
  STORAGE_SERVICE_UUID,
  STORAGE_STATUS_CHAR_UUID,
} from './protocol';
import type {
  PendantBleTransport,
  PendantDeviceDetails,
  PersistedChunk,
  RecoveryChunkStore,
} from './recoverySession';

interface WebBluetoothCharacteristic {
  value?: DataView | null;
  readValue(): Promise<DataView>;
  writeValueWithResponse?(value: BufferSource): Promise<void>;
  writeValue(value: BufferSource): Promise<void>;
  startNotifications(): Promise<WebBluetoothCharacteristic>;
  addEventListener(type: string, listener: (event: Event) => void): void;
  removeEventListener(type: string, listener: (event: Event) => void): void;
}

interface WebBluetoothService {
  getCharacteristic(uuid: string): Promise<WebBluetoothCharacteristic>;
}

interface WebBluetoothGattServer {
  connected: boolean;
  connect(): Promise<WebBluetoothGattServer>;
  disconnect(): void;
  getPrimaryService(uuid: string): Promise<WebBluetoothService>;
}

interface WebBluetoothDevice {
  id: string;
  name?: string;
  gatt?: WebBluetoothGattServer;
  addEventListener(type: string, listener: () => void): void;
  removeEventListener(type: string, listener: () => void): void;
}

interface WebBluetoothNavigator {
  bluetooth?: {
    requestDevice(options: {
      filters?: Array<{ services?: string[]; namePrefix?: string }>;
      optionalServices?: string[];
    }): Promise<WebBluetoothDevice>;
  };
}

export function isWebBluetoothSupported(): boolean {
  if (typeof navigator === 'undefined') return false;
  return Boolean((navigator as unknown as WebBluetoothNavigator).bluetooth);
}

async function readOptionalUtf8(
  server: WebBluetoothGattServer,
  serviceUuid: string,
  charUuid: string,
): Promise<string | null> {
  try {
    const svc = await server.getPrimaryService(serviceUuid);
    const ch = await svc.getCharacteristic(charUuid);
    const dv = await ch.readValue();
    return new TextDecoder()
      .decode(new Uint8Array(dv.buffer, dv.byteOffset, dv.byteLength))
      .replace(/\0+$/, '')
      .trim();
  } catch {
    return null;
  }
}

async function readOptionalBattery(
  server: WebBluetoothGattServer,
): Promise<number | null> {
  try {
    const svc = await server.getPrimaryService(BATTERY_SERVICE_UUID);
    const ch = await svc.getCharacteristic(BATTERY_LEVEL_CHAR_UUID);
    const dv = await ch.readValue();
    return dv.byteLength > 0 ? dv.getUint8(0) : null;
  } catch {
    return null;
  }
}

export async function connectPendantOverWebBluetooth(): Promise<PendantBleTransport> {
  const bt = (navigator as unknown as WebBluetoothNavigator).bluetooth;
  if (!bt) {
    throw new Error(
      'Web Bluetooth is not supported in this browser. Open this page in desktop Chrome or Edge.',
    );
  }

  const device = await bt.requestDevice({
    filters: [
      { services: [STORAGE_SERVICE_UUID] },
      { services: [OMI_AUDIO_SERVICE_UUID] },
      { namePrefix: 'Omi' },
      { namePrefix: 'Friend' },
    ],
    optionalServices: [
      STORAGE_SERVICE_UUID,
      OMI_AUDIO_SERVICE_UUID,
      DEVICE_INFO_SERVICE_UUID,
      BATTERY_SERVICE_UUID,
    ],
  });

  if (!device.gatt) {
    throw new Error('Selected Bluetooth device does not expose a GATT server.');
  }

  const server = await device.gatt.connect();
  const storageService = await server.getPrimaryService(STORAGE_SERVICE_UUID);
  const controlChar = await storageService.getCharacteristic(STORAGE_CONTROL_CHAR_UUID);
  let statusChar: WebBluetoothCharacteristic | null = null;
  try {
    statusChar = await storageService.getCharacteristic(STORAGE_STATUS_CHAR_UUID);
  } catch {
    statusChar = null;
  }

  await controlChar.startNotifications();

  const [firmwareRevision, modelNumber, serialNumber, batteryLevel] = await Promise.all([
    readOptionalUtf8(server, DEVICE_INFO_SERVICE_UUID, FIRMWARE_REVISION_CHAR_UUID),
    readOptionalUtf8(server, DEVICE_INFO_SERVICE_UUID, MODEL_NUMBER_CHAR_UUID),
    readOptionalUtf8(server, DEVICE_INFO_SERVICE_UUID, SERIAL_NUMBER_CHAR_UUID),
    readOptionalBattery(server),
  ]);

  const details: PendantDeviceDetails = {
    deviceId: device.id,
    deviceName: device.name || 'Omi Pendant',
    firmwareRevision,
    modelNumber,
    serialNumber,
    batteryLevel,
  };

  return {
    details,
    get connected() {
      return Boolean(device.gatt?.connected);
    },
    async readStatusRaw() {
      if (!statusChar) return null;
      const dv = await statusChar.readValue();
      return new Uint8Array(dv.buffer, dv.byteOffset, dv.byteLength);
    },
    async writeControl(command: Uint8Array) {
      assertReadOnlyCommand(command);
      const copy = new Uint8Array(command);
      if (controlChar.writeValueWithResponse) {
        await controlChar.writeValueWithResponse(copy);
      } else {
        await controlChar.writeValue(copy);
      }
    },
    onNotification(listener: (bytes: Uint8Array) => void) {
      const handler = (event: Event) => {
        const target = event.target as unknown as WebBluetoothCharacteristic | null;
        const dv = target?.value;
        if (!dv) return;
        listener(
          new Uint8Array(dv.buffer.slice(dv.byteOffset, dv.byteOffset + dv.byteLength)),
        );
      };
      controlChar.addEventListener('characteristicvaluechanged', handler);
      return () => controlChar.removeEventListener('characteristicvaluechanged', handler);
    },
    onDisconnect(listener: () => void) {
      device.addEventListener('gattserverdisconnected', listener);
      return () => device.removeEventListener('gattserverdisconnected', listener);
    },
    async disconnect() {
      if (device.gatt?.connected) {
        device.gatt.disconnect();
      }
    },
  };
}

interface StoredChunkRow {
  key: string;
  sessionId: string;
  startSeq: string;
  endSeq: string;
  bytes: Uint8Array;
}

const DB_NAME = 'omi-pendant-recovery-v1';
const STORE_NAME = 'chunks';

export class IndexedDbChunkStore implements RecoveryChunkStore {
  private dbPromise: Promise<IDBPDatabase> | null = null;

  private getDb(): Promise<IDBPDatabase> {
    if (!this.dbPromise) {
      this.dbPromise = openDB(DB_NAME, 1, {
        upgrade(db) {
          if (!db.objectStoreNames.contains(STORE_NAME)) {
            const store = db.createObjectStore(STORE_NAME, { keyPath: 'key' });
            store.createIndex('by-session', 'sessionId');
          }
        },
      });
    }
    return this.dbPromise;
  }

  async saveChunk(chunk: PersistedChunk): Promise<void> {
    const db = await this.getDb();
    const row: StoredChunkRow = {
      key: `${chunk.sessionId}:${chunk.startSeq.toString().padStart(20, '0')}`,
      sessionId: chunk.sessionId,
      startSeq: chunk.startSeq.toString(),
      endSeq: chunk.endSeq.toString(),
      bytes: chunk.bytes,
    };
    await db.put(STORE_NAME, row);
  }

  async listChunks(sessionId: string): Promise<PersistedChunk[]> {
    const db = await this.getDb();
    const rows = (await db.getAllFromIndex(
      STORE_NAME,
      'by-session',
      sessionId,
    )) as StoredChunkRow[];
    rows.sort((a, b) => (BigInt(a.startSeq) < BigInt(b.startSeq) ? -1 : 1));
    return rows.map((r) => ({
      sessionId: r.sessionId,
      startSeq: BigInt(r.startSeq),
      endSeq: BigInt(r.endSeq),
      bytes: r.bytes instanceof Uint8Array ? r.bytes : new Uint8Array(r.bytes),
    }));
  }

  async clearSession(sessionId: string): Promise<void> {
    const db = await this.getDb();
    const tx = db.transaction(STORE_NAME, 'readwrite');
    const index = tx.store.index('by-session');
    let cursor = await index.openCursor(sessionId);
    while (cursor) {
      await cursor.delete();
      cursor = await cursor.continue();
    }
    await tx.done;
  }
}

export class MemoryChunkStore implements RecoveryChunkStore {
  private rows = new Map<string, PersistedChunk[]>();

  async saveChunk(chunk: PersistedChunk): Promise<void> {
    const list = this.rows.get(chunk.sessionId) ?? [];
    list.push({ ...chunk, bytes: new Uint8Array(chunk.bytes) });
    this.rows.set(chunk.sessionId, list);
  }

  async listChunks(sessionId: string): Promise<PersistedChunk[]> {
    return [...(this.rows.get(sessionId) ?? [])].sort((a, b) =>
      a.startSeq < b.startSeq ? -1 : a.startSeq > b.startSeq ? 1 : 0,
    );
  }

  async clearSession(sessionId: string): Promise<void> {
    this.rows.delete(sessionId);
  }
}
