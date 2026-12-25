import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  TranscriptionSocket,
  unsavedAudioNotice,
  type OutageReport,
} from '../transcriptionSocket';
import { auth, getIdToken } from '../firebase';

vi.mock('../firebase', () => ({
  getIdToken: vi.fn(),
  auth: { currentUser: { uid: 'web-owner' } },
}));
vi.mock('../clientDevice', () => ({
  getWebDeviceIdHash: vi.fn().mockResolvedValue('test-device'),
}));

const CHUNK_MS = 100;
const CHUNK_SAMPLES = 1600; // 100 ms at 16 kHz

/** `online` decides whether a new socket reaches the server or closes with 1006. */
class FakeWebSocket {
  static all: FakeWebSocket[] = [];
  static online = true;
  static hang = false;
  onopen: (() => void) | null = null;
  onmessage: ((event: MessageEvent) => void) | null = null;
  onerror: (() => void) | null = null;
  onclose: ((event: CloseEvent) => void) | null = null;
  binaryType = '';
  bufferedAmount = 0;
  sent: number[] = [];
  close = vi.fn();
  constructor(readonly url: string) {
    FakeWebSocket.all.push(this);
    if (FakeWebSocket.hang) return;
    setTimeout(() => {
      if (!FakeWebSocket.online) return this.drop(1006);
      this.onopen?.();
      this.message({ type: 'auth_response', success: true });
    }, 1);
  }
  send(data: unknown) {
    if (data instanceof ArrayBuffer) this.sent.push(new Int16Array(data)[0]);
  }
  message(data: unknown) {
    this.onmessage?.({ data: JSON.stringify(data) } as MessageEvent);
  }
  ready() {
    this.message({ type: 'service_status', status: 'ready' });
  }
  drop(code: number, reason = '') {
    this.onclose?.({ code, reason } as CloseEvent);
  }
  static get last() {
    return FakeWebSocket.all[FakeWebSocket.all.length - 1];
  }
  static get delivered() {
    return FakeWebSocket.all.flatMap((socket) => socket.sent);
  }
}

let client: TranscriptionSocket;
let nextChunk: number;
const onError = vi.fn();
const onReconnecting = vi.fn();
const onOutageEnd = vi.fn<(report: OutageReport) => void>();

/** Capture for `ms`, one numbered chunk every 100 ms, like the microphone does. */
async function capture(ms: number) {
  for (let elapsed = 0; elapsed < ms; elapsed += CHUNK_MS) {
    client.sendAudio(new Int16Array(CHUNK_SAMPLES).fill(nextChunk++));
    await vi.advanceTimersByTimeAsync(CHUNK_MS);
  }
}

function holdToken() {
  let finish!: (token: string) => void;
  vi.mocked(getIdToken).mockReturnValueOnce(
    new Promise<string>((resolve) => {
      finish = resolve;
    }),
  );
  return finish;
}

async function start(surviveOutages = true) {
  client = new TranscriptionSocket({
    clientConversationId: 'recording-1',
    surviveOutages,
    onSegment: vi.fn(),
    onConnected: vi.fn(),
    onDisconnected: vi.fn(),
    onError,
    onReconnecting,
    onOutageEnd,
  });
  const pending = client.connect();
  await vi.advanceTimersByTimeAsync(1);
  await pending;
  FakeWebSocket.last.ready();
}

const range = (from: number, to: number) =>
  Array.from({ length: to - from }, (_, index) => from + index);

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal('WebSocket', FakeWebSocket);
  vi.mocked(getIdToken).mockResolvedValue('test-token');
  FakeWebSocket.all = [];
  FakeWebSocket.online = true;
  FakeWebSocket.hang = false;
  nextChunk = 0;
});
afterEach(() => {
  client.disconnect();
  (auth as { currentUser: unknown }).currentUser = { uid: 'web-owner' };
  vi.clearAllMocks();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('recording through a dropped connection', () => {
  it('sends every chunk once and in order across a 20-second outage', async () => {
    await start();
    await capture(1000);

    FakeWebSocket.online = false;
    FakeWebSocket.last.drop(1006);
    expect(onReconnecting).toHaveBeenCalledOnce();
    await capture(20_000);
    expect(FakeWebSocket.delivered).toEqual(range(0, 10));

    FakeWebSocket.online = true;
    await capture(5000);
    FakeWebSocket.last.ready();
    await capture(60_000);

    expect(FakeWebSocket.delivered).toEqual(range(0, nextChunk));
    expect(nextChunk).toBe(860);
    expect(onError).not.toHaveBeenCalled();
    expect(onOutageEnd).toHaveBeenCalledOnce();
    expect(onOutageEnd.mock.calls[0][0]).toMatchObject({
      outcome: 'recovered',
      unsavedSeconds: 0,
      deliveredSeconds: 25,
    });
    for (const socket of FakeWebSocket.all)
      expect(socket.url).toContain('client_conversation_id=recording-1');
  });

  it('resends only what the browser had not put on the network', async () => {
    await start();
    await capture(700);
    // The last two chunks, and part of the one before, never leave the browser.
    FakeWebSocket.last.bufferedAmount = CHUNK_SAMPLES * 2 * 2 + 10;
    await capture(300);
    const first = FakeWebSocket.last;
    first.drop(1006);
    await vi.advanceTimersByTimeAsync(1010);
    FakeWebSocket.last.ready();
    expect(FakeWebSocket.last).not.toBe(first);
    expect(FakeWebSocket.last.sent).toEqual([7, 8, 9]);
  });

  it('keeps held audio when the server closes again before it is ready', async () => {
    await start();
    FakeWebSocket.last.drop(1006);
    await capture(1500);
    expect(FakeWebSocket.all).toHaveLength(2);
    FakeWebSocket.last.drop(1013, 'Recording producer is still draining; retry');
    await capture(2500);
    expect(FakeWebSocket.delivered).toEqual([]);
    FakeWebSocket.last.ready();
    expect(FakeWebSocket.last.sent).toEqual(range(0, 40));
    expect(onOutageEnd).toHaveBeenCalledOnce();
  });

  it('sends held audio when an authenticated server never says ready', async () => {
    await start();
    FakeWebSocket.last.drop(1006);
    await capture(17_000);
    await vi.advanceTimersByTimeAsync(15_000);
    expect(FakeWebSocket.delivered).toEqual(range(0, 170));
  });

  it('survives an attempt that hangs for the whole connection timeout', async () => {
    await start();
    FakeWebSocket.hang = true;
    FakeWebSocket.last.drop(1006);
    await capture(16_500);
    expect(onError).not.toHaveBeenCalled();
    FakeWebSocket.hang = false;
    await capture(2000);
    FakeWebSocket.last.ready();
    await vi.advanceTimersByTimeAsync(15_000);
    expect(FakeWebSocket.last.sent).toEqual(range(0, 185));
  });

  it('retries a token read that fails while offline', async () => {
    await start();
    vi.mocked(getIdToken).mockResolvedValueOnce(null);
    FakeWebSocket.last.drop(1006);
    await capture(1500);
    expect(onError).not.toHaveBeenCalled();
    await capture(2000);
    FakeWebSocket.last.ready();
    expect(FakeWebSocket.last.sent).toEqual(range(0, 35));
  });

  it('never sends held audio to an account that signed in during the outage', async () => {
    await start();
    FakeWebSocket.last.drop(1006);
    (auth as { currentUser: unknown }).currentUser = { uid: 'someone-else' };
    await capture(3000);
    expect(FakeWebSocket.all).toHaveLength(1);
    expect(FakeWebSocket.delivered).toEqual([]);
    expect(onOutageEnd.mock.calls[0][0]).toMatchObject({ outcome: 'refused' });
    expect(onError).toHaveBeenCalledOnce();
    expect(onError.mock.calls[0][0]).toContain('You are signed out.');
  });

  it.each([['ready'], ['stop']])(
    'keeps held audio back when the account changes before %s',
    async (end) => {
      onError.mockImplementation(() => client.disconnect()); // as the recorder does
      await start();
      FakeWebSocket.last.drop(1006);
      await capture(1500);
      expect(FakeWebSocket.all).toHaveLength(2);
      (auth as { currentUser: unknown }).currentUser = { uid: 'someone-else' };
      if (end === 'ready') FakeWebSocket.last.ready();
      else client.disconnect();
      expect(FakeWebSocket.delivered).toEqual([]);
      expect(onOutageEnd).toHaveBeenCalledOnce();
      expect(onError).toHaveBeenCalledOnce();
      onError.mockReset();
    },
  );

  it('keeps a quick token refresh silent and sends the held chunks once', async () => {
    await start();
    await vi.advanceTimersByTimeAsync(50 * 60 * 1000);
    await capture(500);
    FakeWebSocket.last.ready();
    await capture(500);
    await vi.advanceTimersByTimeAsync(16_000);
    expect(FakeWebSocket.delivered).toEqual(range(0, 10));
    expect(onReconnecting).not.toHaveBeenCalled();
    expect(onOutageEnd).not.toHaveBeenCalled();
    expect(onError).not.toHaveBeenCalled();
  });

  it('accounts for unsent audio when stopped during a token read', async () => {
    await start();
    const finish = holdToken();
    await vi.advanceTimersByTimeAsync(50 * 60 * 1000);
    await capture(3000);
    client.disconnect();
    finish('late');
    await vi.advanceTimersByTimeAsync(301_000);
    expect(onReconnecting).not.toHaveBeenCalled();
    expect(onOutageEnd).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({
        outcome: 'stopped',
        unsavedSeconds: 3,
        deliveredSeconds: 0,
      }),
    );
    expect(FakeWebSocket.all).toHaveLength(1);
    expect(onError).not.toHaveBeenCalled();
  });

  it('keeps everything when a slow token refresh recovers', async () => {
    await start();
    const finish = holdToken();
    await vi.advanceTimersByTimeAsync(50 * 60 * 1000);
    await capture(150_000);
    finish('fresh');
    await vi.advanceTimersByTimeAsync(10);
    FakeWebSocket.last.ready();
    await vi.advanceTimersByTimeAsync(300_000);
    expect(FakeWebSocket.delivered).toEqual(range(0, 1500));
    expect(onReconnecting).toHaveBeenCalledOnce();
    expect(onOutageEnd).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({
        outcome: 'recovered',
        unsavedSeconds: 0,
        deliveredSeconds: 150,
      }),
    );
    expect(onError).not.toHaveBeenCalled();
  });

  it('includes a stalled refresh token read in the five-minute limit', async () => {
    await start();
    const finish = holdToken();
    await vi.advanceTimersByTimeAsync(50 * 60 * 1000);
    await capture(15_000);
    expect(onReconnecting).toHaveBeenCalledOnce();
    await capture(285_000);
    finish('late');
    await vi.advanceTimersByTimeAsync(1000);
    expect(FakeWebSocket.all).toHaveLength(1);
    expect(onError).toHaveBeenCalledExactlyOnceWith(
      'Recording stopped. The connection did not come back. About 5 min of audio was not saved.',
    );
    expect(onOutageEnd).toHaveBeenCalledExactlyOnceWith(
      expect.objectContaining({
        outcome: 'expired',
        unsavedSeconds: 300,
        deliveredSeconds: 0,
      }),
    );
  });

  it('holds audio when the connection drops during a token refresh', async () => {
    await start();
    await vi.advanceTimersByTimeAsync(50 * 60 * 1000 - 1);
    FakeWebSocket.online = false;
    await capture(3000);
    expect(onReconnecting).toHaveBeenCalledOnce();
    FakeWebSocket.online = true;
    await capture(3000);
    FakeWebSocket.last.ready();
    await vi.advanceTimersByTimeAsync(1000);
    expect(FakeWebSocket.delivered).toEqual(range(0, 60));
    expect(onError).not.toHaveBeenCalled();
  });

  it('delivers a four-minute outage whole, no faster than live transcription takes it', async () => {
    await start();
    FakeWebSocket.online = false;
    FakeWebSocket.last.drop(1006);
    await capture(240_000);
    FakeWebSocket.online = true;
    const sockets = FakeWebSocket.all.length;
    while (FakeWebSocket.all.length === sockets) await capture(100);
    await capture(100);
    FakeWebSocket.last.ready();
    expect(FakeWebSocket.last.sent).toHaveLength(50); // 5 s
    for (let second = 1; second <= 60; second++) {
      await capture(1000);
      expect(FakeWebSocket.last.sent.length).toBeLessThanOrEqual(50 + second * 15); // 1.5x
    }
    await capture(600_000);
    expect(FakeWebSocket.last.sent).toEqual(range(0, nextChunk));
    expect(onOutageEnd.mock.calls[0][0]).toMatchObject({ unsavedSeconds: 0 });
  });

  it('keeps order when the connection drops again mid-replay', async () => {
    await start();
    FakeWebSocket.last.drop(1006);
    await capture(1500);
    await capture(12_000);
    FakeWebSocket.last.ready();
    await capture(2000);
    FakeWebSocket.last.drop(1006);
    await capture(1500);
    FakeWebSocket.last.ready();
    await capture(60_000);
    expect(FakeWebSocket.delivered).toEqual(range(0, nextChunk));
  });

  it('hands over the rest when the user stops mid-replay', async () => {
    await start();
    FakeWebSocket.last.drop(1006);
    await capture(14_000);
    FakeWebSocket.last.ready();
    expect(FakeWebSocket.last.sent).toHaveLength(50);
    client.disconnect();
    expect(FakeWebSocket.delivered).toEqual(range(0, 140));
    expect(vi.getTimerCount()).toBe(0);
  });

  it('says what was lost when a second long outage passes the memory limit', async () => {
    await start();
    FakeWebSocket.online = false;
    FakeWebSocket.last.drop(1006);
    await capture(200_000);
    FakeWebSocket.online = true;
    await capture(25_000);
    FakeWebSocket.last.ready();
    await capture(1000);
    FakeWebSocket.online = false;
    FakeWebSocket.last.drop(1006);
    await capture(200_000);
    FakeWebSocket.online = true;
    await capture(25_000);
    FakeWebSocket.last.ready();
    const lost = onOutageEnd.mock.calls[1][0].unsavedSeconds;
    expect(lost).toBeGreaterThan(80);
    await capture(1_200_000);
    expect(FakeWebSocket.delivered).toHaveLength(nextChunk - lost * 10);
  });

  it('stops after five minutes and says how much was not saved', async () => {
    await start();
    FakeWebSocket.online = false;
    FakeWebSocket.last.drop(1006);
    await capture(299_900);
    expect(onError).not.toHaveBeenCalled();
    await capture(200);
    expect(onError).toHaveBeenCalledExactlyOnceWith(
      'Recording stopped. The connection did not come back. About 5 min of audio was not saved.',
    );
    expect(onOutageEnd.mock.calls[0][0].outcome).toBe('expired');
    const attempts = FakeWebSocket.all.length;
    await vi.advanceTimersByTimeAsync(600_000);
    expect(FakeWebSocket.all).toHaveLength(attempts);
  });

  it.each([
    ['policy', 1008, 'Conversation was deleted'],
    ['unsupported audio', 1003, 'bad codec'],
    ['sign-in', 4004, 'relogin'],
  ])('never retries a %s refusal', async (_name, code, reason) => {
    await start();
    FakeWebSocket.last.drop(code, reason);
    expect(onError).toHaveBeenCalledOnce();
    expect(onOutageEnd.mock.calls[0][0].outcome).toBe('refused');
    await vi.advanceTimersByTimeAsync(600_000);
    expect(FakeWebSocket.all).toHaveLength(1);
  });

  it('never retries a failure the server marks as not retryable', async () => {
    await start();
    FakeWebSocket.last.message({
      type: 'service_status',
      status: 'stt_failed',
      retryable: false,
    });
    FakeWebSocket.last.drop(1011);
    await vi.advanceTimersByTimeAsync(600_000);
    expect(onError).toHaveBeenCalledOnce();
    expect(FakeWebSocket.all).toHaveLength(1);
  });

  it('never retries a rejected sign-in or a signed-out account', async () => {
    await start();
    FakeWebSocket.hang = true;
    FakeWebSocket.last.drop(1006);
    await capture(1500);
    FakeWebSocket.last.message({ type: 'auth_response', success: false });
    expect(onError).toHaveBeenCalledExactlyOnceWith(
      'Recording stopped. The server did not accept your sign-in. About 2 sec of audio was not saved.',
    );
    await vi.advanceTimersByTimeAsync(600_000);
    expect(FakeWebSocket.all).toHaveLength(2);
    client.disconnect();

    onError.mockClear();
    FakeWebSocket.hang = false;
    await start();
    const sockets = FakeWebSocket.all.length;
    (auth as { currentUser: unknown }).currentUser = null;
    vi.mocked(getIdToken).mockResolvedValue(null);
    FakeWebSocket.last.drop(1006);
    await vi.advanceTimersByTimeAsync(600_000);
    expect(onError).toHaveBeenCalledOnce();
    expect(FakeWebSocket.all).toHaveLength(sockets);
  });

  it('reports unsent audio and stops retrying when the user stops', async () => {
    await start();
    FakeWebSocket.online = false;
    FakeWebSocket.last.drop(1006);
    await capture(5000);
    client.disconnect();
    expect(onOutageEnd.mock.calls[0][0]).toMatchObject({
      outcome: 'stopped',
      unsavedSeconds: 5,
    });
    const attempts = FakeWebSocket.all.length;
    await vi.advanceTimersByTimeAsync(600_000);
    expect(FakeWebSocket.all).toHaveLength(attempts);
  });

  it('hands over held audio when the user stops before the server is ready', async () => {
    await start();
    FakeWebSocket.last.drop(1006);
    await capture(1500);
    client.disconnect();
    expect(FakeWebSocket.last.sent).toEqual(range(0, 15));
    expect(onOutageEnd.mock.calls[0][0]).toMatchObject({ unsavedSeconds: 0 });
  });

  it('switched off: stops after three quick retries, as before', async () => {
    await start(false);
    FakeWebSocket.online = false;
    FakeWebSocket.last.drop(1006);
    await vi.advanceTimersByTimeAsync(7000);
    expect(FakeWebSocket.all).toHaveLength(4);
    expect(onError).toHaveBeenCalledExactlyOnceWith('Transcription disconnected');
    expect(onReconnecting).not.toHaveBeenCalled();
    expect(onOutageEnd).not.toHaveBeenCalled();
  });
});

it('describes lost audio in plain words', () => {
  expect(unsavedAudioNotice(0.3)).toBe('');
  expect(unsavedAudioNotice(42)).toBe('About 42 sec of audio was not saved.');
  expect(unsavedAudioNotice(125)).toBe('About 2 min 5 sec of audio was not saved.');
});
