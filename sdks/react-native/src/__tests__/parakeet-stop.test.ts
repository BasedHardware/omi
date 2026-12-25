import { createParakeetTranscriber } from '../stt/parakeet';

class FakeSocket {
  static OPEN = 1;
  static last: FakeSocket;
  readyState = 1;
  binaryType = '';
  sent: unknown[] = [];
  closeCount = 0;
  sendError: Error | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onclose: (() => void) | null = null;

  constructor(readonly url: string) {
    FakeSocket.last = this;
  }

  send(data: unknown) {
    if (this.sendError) throw this.sendError;
    this.sent.push(data);
  }

  close() {
    this.closeCount += 1;
    this.readyState = 3;
  }

  receive(message: object) {
    if (this.readyState === 1)
      this.onmessage?.({ data: JSON.stringify(message) });
  }
}

describe('createParakeetTranscriber stop', () => {
  const realWebSocket = globalThis.WebSocket;
  let received: string[];

  const start = () => {
    received = [];
    const transcriber = createParakeetTranscriber({
      apiUrl: 'https://stt.example.com',
      onTranscript: (text) => received.push(text),
    });
    FakeSocket.last.receive({ type: 'ready' });
    return { transcriber, socket: FakeSocket.last };
  };

  beforeEach(() => {
    jest.useFakeTimers();
    (globalThis as any).WebSocket = FakeSocket;
  });
  afterEach(() => {
    jest.useRealTimers();
    (globalThis as any).WebSocket = realWebSocket;
  });

  test('delivers the last words and stops waiting once the server closes', () => {
    const { transcriber, socket } = start();
    transcriber.stop();
    transcriber.stop();
    transcriber.appendPcm(new Uint8Array([1]));
    socket.receive({ text: 'last words' });
    expect(received).toEqual(['last words']);
    expect(socket.sent).toEqual(['finalize']);
    expect(socket.closeCount).toBe(0);
    socket.onclose?.();
    expect(jest.getTimerCount()).toBe(0);
  });

  test('closes after five seconds when the server does not', () => {
    const { transcriber, socket } = start();
    transcriber.stop();
    jest.advanceTimersByTime(4999);
    expect(socket.closeCount).toBe(0);
    jest.advanceTimersByTime(1);
    expect(socket.closeCount).toBe(1);
  });

  test('closes at once when nothing can be sent', () => {
    let { transcriber, socket } = start();
    socket.readyState = 0;
    transcriber.stop();
    expect(socket.closeCount).toBe(1);

    ({ transcriber, socket } = start());
    socket.sendError = new Error('synthetic send failure');
    transcriber.stop();
    expect(socket.closeCount).toBe(1);
    expect(jest.getTimerCount()).toBe(0);
  });
});
