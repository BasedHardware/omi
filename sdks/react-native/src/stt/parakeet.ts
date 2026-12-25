import type { StreamingTranscriber, TranscriptHandler } from './types';

export function parakeetWsUrl(apiUrl: string, sampleRate = 16000): string {
  let base = apiUrl.trim().replace(/\/+$/, '');
  base = base.replace(/^https:/, 'wss:').replace(/^http:/, 'ws:');
  return `${base}/v3/stream?sample_rate=${sampleRate}`;
}

export function createParakeetTranscriber(options: {
  apiUrl: string;
  sampleRate?: number;
  onTranscript: TranscriptHandler;
}): StreamingTranscriber {
  const sampleRate = options.sampleRate ?? 16000;
  const url = parakeetWsUrl(options.apiUrl, sampleRate);
  const ws = new WebSocket(url);
  ws.binaryType = 'arraybuffer';
  let ready = false;
  let stopped = false;

  ws.onmessage = (event) => {
    if (typeof event.data !== 'string') return;
    try {
      const data = JSON.parse(event.data);
      if (data?.type === 'ready') {
        ready = true;
        return;
      }
      const text =
        data?.text ||
        data?.transcript ||
        (Array.isArray(data?.segments)
          ? data.segments.map((s: any) => s.text || s.transcript || '').filter(Boolean).join(' ')
          : '');
      if (text) options.onTranscript(text);
    } catch {
      // ignore
    }
  };

  return {
    appendPcm(chunk) {
      if (ready && !stopped && ws.readyState === WebSocket.OPEN) {
        ws.send(chunk);
      }
    },
    stop() {
      if (stopped) return;
      stopped = true;
      try {
        if (ws.readyState === WebSocket.OPEN) {
          ws.send('finalize');
          // The last words arrive after this; the server then closes the socket.
          const timer = setTimeout(() => ws.close(), 5000);
          ws.onclose = () => clearTimeout(timer);
          return;
        }
      } catch {
        // ignore
      }
      ws.close();
    },
  };
}
