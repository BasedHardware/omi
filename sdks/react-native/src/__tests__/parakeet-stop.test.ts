import { createParakeetTranscriber } from '../stt/parakeet';
import { createTranscriber } from '../stt';

class FakeSocket {
  static OPEN = 1;
  static last: FakeSocket;
  readyState = 1;
  binaryType = 'arraybuffer';
  events: unknown[] = [];
  onmessage: ((event: { data: string }) => void) | null = null;
  onclose: ((event: { type: string }) => void) | null = null;

  constructor() {
    FakeSocket.last = this;
  }

  send(data: unknown) {
    this.events.push(data);
  }

  close() {
    this.events.push('close');
    this.readyState = 3;
  }

  emit(message: object) {
    if (this.readyState !== 1) return;
    this.onmessage?.({ data: JSON.stringify(message) });
  }

  serverClose() {
    this.readyState = 3;
    this.onclose?.({ type: 'close' });
  }
}

describe('createParakeetTranscriber stop', () => {
  const realWebSocket = globalThis.WebSocket;
  beforeEach(() => {
    jest.useFakeTimers();
    globalThis.WebSocket = FakeSocket as unknown as typeof WebSocket;
  });
  afterEach(() => {
    jest.useRealTimers();
    globalThis.WebSocket = realWebSocket;
  });

  test('delivers the tail the server sends after finalize', () => {
    const received: string[] = [];
    const transcriber = createParakeetTranscriber({
      apiUrl: 'https://parakeet.example',
      drainTimeoutMs: 5000,
      onTranscript: (text) => received.push(text),
    });
    const socket = FakeSocket.last;
    const pcm = new Uint8Array([1, 2]);
    socket.emit({ type: 'ready' });
    transcriber.appendPcm(pcm);
    transcriber.stop();
    socket.emit({ text: 'final words' });
    transcriber.appendPcm(new Uint8Array([3, 4]));
    transcriber.stop();
    expect(received).toEqual(['final words']);
    expect(socket.events).toEqual([pcm, 'finalize']);
    socket.serverClose();
    expect(jest.getTimerCount()).toBe(0);
  });

  test('closes at the drain deadline set through the shared factory', () => {
    const transcriber = createTranscriber('parakeet', {
      apiUrl: 'https://parakeet.example',
      drainTimeoutMs: 200,
      onTranscript: () => undefined,
    });
    transcriber.stop();
    jest.advanceTimersByTime(199);
    expect(FakeSocket.last.events).toEqual(['finalize']);
    jest.advanceTimersByTime(1);
    expect(FakeSocket.last.events).toEqual(['finalize', 'close']);
  });

  test('closes immediately when the drain option is omitted', () => {
    const transcriber = createParakeetTranscriber({
      apiUrl: 'https://parakeet.example',
      onTranscript: () => undefined,
    });
    transcriber.stop();
    expect(FakeSocket.last.events).toEqual(['finalize', 'close']);
    expect(jest.getTimerCount()).toBe(0);
  });
});
