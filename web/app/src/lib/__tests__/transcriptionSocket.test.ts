import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { TranscriptionSocket } from '../transcriptionSocket';
import { getIdToken } from '../firebase';

vi.mock('../firebase', () => ({
  getIdToken: vi.fn().mockResolvedValue('test-token'),
  auth: { currentUser: { uid: 'web-owner' } },
}));
vi.mock('../clientDevice', () => ({
  getWebDeviceIdHash: vi.fn().mockResolvedValue('test-device'),
}));

// No real network: every WebSocket operation stays in this fake.
class FakeWebSocket {
  static current: FakeWebSocket;
  onopen: (() => void) | null = null;
  onmessage: ((event: MessageEvent) => void) | null = null;
  onerror: (() => void) | null = null;
  onclose: ((event: CloseEvent) => void) | null = null;
  binaryType = '';
  send = vi.fn();
  close = vi.fn();
  constructor() {
    FakeWebSocket.current = this;
  }
  message(data: unknown) {
    this.onmessage?.({ data: JSON.stringify(data) } as MessageEvent);
  }
}

let client: TranscriptionSocket;
beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal('WebSocket', FakeWebSocket);
});
afterEach(() => {
  client?.disconnect();
  vi.mocked(getIdToken).mockReset();
  vi.mocked(getIdToken).mockResolvedValue('test-token');
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

// connect() resolves only after auth_response, so start it and return the socket it built.
async function beginConnect(socketClient: TranscriptionSocket) {
  const previous = FakeWebSocket.current;
  const pending = socketClient.connect();
  let socket: FakeWebSocket | undefined;
  for (let i = 0; i < 20; i++) {
    await Promise.resolve();
    if (FakeWebSocket.current && FakeWebSocket.current !== previous) {
      socket = FakeWebSocket.current;
      break;
    }
  }
  if (!socket) throw new Error('connect() did not construct a WebSocket');
  return { pending, socket };
}

async function connect() {
  const onServerBatch = vi.fn();
  const onSegment = vi.fn();
  client = new TranscriptionSocket({
    onServerBatch,
    onSegment,
    onConnected: vi.fn(),
    onDisconnected: vi.fn(),
    onError: vi.fn(),
  });
  const { pending, socket } = await beginConnect(client);
  socket.onopen?.();
  socket.message({ type: 'auth_response', success: true });
  await pending;
  return { socket, onServerBatch, onSegment };
}

describe('server batch ready mode', () => {
  it('reports explicit batch, resets on a live ready, and still sends audio', async () => {
    const { socket, onServerBatch } = await connect();
    socket.message({ type: 'service_status', status: 'ready', server_batch_only: true });
    expect(onServerBatch).toHaveBeenLastCalledWith(true);
    const pcm = new Int16Array([1, 2, 3]);
    client.sendAudio(pcm);
    expect(socket.send).toHaveBeenLastCalledWith(pcm.buffer);
    socket.message({ type: 'service_status', status: 'ready', server_batch_only: false });
    expect(onServerBatch).toHaveBeenLastCalledWith(false);
    socket.message({ type: 'service_status', status: 'ready' });
    expect(onServerBatch).toHaveBeenLastCalledWith(false);
  });

  it('keeps deferred/legacy ready live and ignores unrelated statuses', async () => {
    const { socket, onServerBatch, onSegment } = await connect();
    socket.message({
      type: 'service_status',
      status: 'initiating',
      server_batch_only: true,
    });
    socket.message({
      type: 'service_status',
      status: 'stt_failed',
      server_batch_only: true,
    });
    expect(onServerBatch).not.toHaveBeenCalled();
    socket.message({ type: 'service_status', status: 'ready', local_preview: true });
    expect(onServerBatch).toHaveBeenLastCalledWith(false);
    socket.message({
      type: 'service_status',
      status: 'ready',
      server_batch_only: 'true',
    });
    expect(onServerBatch).toHaveBeenLastCalledWith(false);
    socket.message([{ id: 'live', text: 'Live words', speaker: 0 }]);
    expect(onSegment).toHaveBeenCalledWith(
      expect.objectContaining({ text: 'Live words' }),
    );
  });

  it('ignores a retired socket ready after reconnection', async () => {
    const { socket, onServerBatch } = await connect();
    client.disconnect();
    const { pending, socket: replacement } = await beginConnect(client);
    const ignored = pending.catch(() => {});
    socket.message({ type: 'service_status', status: 'ready', server_batch_only: true });
    expect(onServerBatch).not.toHaveBeenCalled();
    replacement.message({ type: 'service_status', status: 'ready' });
    expect(onServerBatch).toHaveBeenLastCalledWith(false);
    client.disconnect();
    await ignored;
  });
});

describe('recording failure', () => {
  it('fails once on the 101st buffered chunk and does not flush that ring', async () => {
    const onError = vi.fn();
    const onConnected = vi.fn();
    client = new TranscriptionSocket({
      onSegment: vi.fn(),
      onConnected,
      onDisconnected: vi.fn(),
      onError,
    });
    const { pending, socket } = await beginConnect(client);
    const ignored = pending.catch(() => {});
    for (let i = 0; i < 100; i++) client.sendAudio(new Int16Array([i]));
    expect(onError).not.toHaveBeenCalled();
    client.sendAudio(new Int16Array([100]));
    expect(onError).toHaveBeenCalledTimes(1);
    expect(onError).toHaveBeenCalledWith('Audio stopped reaching transcription');
    socket.onopen?.();
    socket.message({ type: 'auth_response', success: true });
    const binarySends = socket.send.mock.calls.filter(
      (call) => call[0] instanceof ArrayBuffer,
    );
    expect(binarySends).toHaveLength(0);
    expect(onConnected).not.toHaveBeenCalled();
    await ignored;
  });

  it('rejects connect() when the server closes before auth', async () => {
    const onError = vi.fn();
    client = new TranscriptionSocket({
      onSegment: vi.fn(),
      onConnected: vi.fn(),
      onDisconnected: vi.fn(),
      onError,
    });
    const { pending, socket } = await beginConnect(client);
    socket.onopen?.();
    socket.onclose?.({ code: 1000 } as CloseEvent);
    await expect(pending).rejects.toThrow('Transcription disconnected');
  });

  it('fails connect() when the socket opens but auth_response never arrives', async () => {
    const onError = vi.fn();
    client = new TranscriptionSocket({
      onSegment: vi.fn(),
      onConnected: vi.fn(),
      onDisconnected: vi.fn(),
      onError,
    });
    const { pending, socket } = await beginConnect(client);
    const settled = expect(pending).rejects.toThrow(
      'Connection timeout - server unreachable',
    );
    socket.onopen?.();
    await vi.advanceTimersByTimeAsync(15000);
    await settled;
    expect(onError).toHaveBeenCalledWith('Connection timeout - server unreachable');
  });

  it('times out an auto-reconnected socket if auth_response never arrives', async () => {
    const onError = vi.fn();
    client = new TranscriptionSocket({
      onSegment: vi.fn(),
      onConnected: vi.fn(),
      onDisconnected: vi.fn(),
      onError,
    });
    const { pending, socket } = await beginConnect(client);
    socket.onopen?.();
    socket.message({ type: 'auth_response', success: true });
    await pending;

    // Unexpected close triggers auto-reconnect after 1000ms.
    socket.onclose?.({ code: 1006 } as CloseEvent);
    await vi.advanceTimersByTimeAsync(1000);
    for (let i = 0; i < 10; i++) await Promise.resolve();

    const replacement = FakeWebSocket.current;
    expect(replacement).not.toBe(socket);
    replacement.onopen?.();
    await vi.advanceTimersByTimeAsync(15000);
    expect(onError).toHaveBeenCalledWith('Connection timeout - server unreachable');
  });

  it('surfaces token-refresh failure and a later ring overflow', async () => {
    vi.mocked(getIdToken).mockReset();
    vi.mocked(getIdToken)
      .mockResolvedValueOnce('test-token')
      .mockRejectedValueOnce(new Error('expired'));
    const onError = vi.fn();
    client = new TranscriptionSocket({
      onSegment: vi.fn(),
      onConnected: vi.fn(),
      onDisconnected: vi.fn(),
      onError,
    });
    const { pending, socket } = await beginConnect(client);
    socket.onopen?.();
    socket.message({ type: 'auth_response', success: true });
    await pending;

    await vi.advanceTimersByTimeAsync(50 * 60 * 1000);
    await vi.advanceTimersByTimeAsync(100);
    for (let i = 0; i < 10; i++) await Promise.resolve();

    expect(onError).toHaveBeenCalledWith(
      'Failed to refresh connection - please restart recording',
    );
    onError.mockClear();
    for (let i = 0; i < 100; i++) client.sendAudio(new Int16Array([i]));
    expect(onError).not.toHaveBeenCalled();
    client.sendAudio(new Int16Array([100]));
    expect(onError).toHaveBeenCalledTimes(1);
    expect(onError).toHaveBeenCalledWith('Audio stopped reaching transcription');
  });
});
