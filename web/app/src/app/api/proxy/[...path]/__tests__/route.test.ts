import { afterEach, describe, expect, it, vi } from 'vitest';
import { GET, POST, PUT } from '@/app/api/proxy/[...path]/route';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('authenticated proxy handler', () => {
  it('keeps the no-store policy on separate phone audio downloads', async () => {
    const bytes = new Uint8Array([82, 73, 70, 70, 255, 0]);
    const upstream = new Response(bytes, {
      headers: {
        'Content-Disposition':
          'attachment; filename=conversation_phone_audio_original.wav',
        'Content-Type': 'audio/wav',
        'Cache-Control': 'private, no-store',
      },
    });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(upstream));
    const response = await GET(
      new Request(
        'https://app.example.com/api/proxy/v1/sync/audio/c/bp_wh_original?format=wav',
        {
          headers: { Authorization: 'Bearer test-token' },
        },
      ),
    );
    expect(response.headers.get('cache-control')).toBe('private, no-store');
    expect(new Uint8Array(await response.arrayBuffer())).toEqual(bytes);
  });

  it.each([
    ['GET', 'conversations/c', '1', '1'],
    ['GET', 'conversations/c', '', null],
    ['GET', 'conversations/c', '0', null],
    ['GET', 'conversations/c?status_poll=1', '1', null],
    ['GET', 'conversations', '1', null],
    ['GET', 'conversations/c/messages', '1', null],
    ['GET', 'memories/c', '1', null],
    ['POST', 'conversations/c', '1', null],
  ] as const)(
    'forwards detail intent on %s %s with marker "%s"',
    async (method, path, marker, expected) => {
      const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));
      vi.stubGlobal('fetch', fetchMock);
      const headers = new Headers({ Authorization: 'Bearer test-token' });
      if (marker) headers.set('X-Omi-Recording-Detail', marker);
      const request = new Request(`https://app.example.com/api/proxy/v1/${path}`, {
        method,
        headers,
      });
      await (method === 'GET' ? GET : POST)(request);
      const forwarded = new Headers(fetchMock.mock.calls[0][1].headers);
      expect(forwarded.get('X-Omi-Recording-Detail')).toBe(expected);
    },
  );

  it('forwards a PUT with its body', async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));
    vi.stubGlobal('fetch', fetchMock);
    const body = JSON.stringify({ url: 'https://a.test/new' });
    await PUT(
      new Request('https://app.example.com/api/proxy/v1/users/developer/webhook/w', {
        method: 'PUT',
        headers: { Authorization: 'Bearer test-token' },
        body,
      }),
    );
    expect(fetchMock.mock.calls[0][0]).toMatch(/\/v1\/users\/developer\/webhook\/w$/);
    expect(fetchMock.mock.calls[0][1]).toMatchObject({ method: 'PUT', body });
  });

  it('forwards the export stream and its download headers before upstream EOF', async () => {
    let upstream!: ReadableStreamDefaultController<Uint8Array>;
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        upstream = controller;
      },
    });
    const headers = {
      'Content-Type': 'application/json',
      'Content-Disposition': 'attachment; filename="omi-export.json"',
      'Cache-Control': 'private, no-store',
      'X-Accel-Buffering': 'no',
    };
    const fetch = vi.fn().mockResolvedValue(new Response(body, { headers }));
    vi.stubGlobal('fetch', fetch);

    const response = await GET(
      new Request('https://app.example.com/api/proxy/v1/users/export?stream=true', {
        headers: { Authorization: 'Bearer test-token' },
      }),
    );
    expect(fetch).toHaveBeenCalledWith(
      'https://api.omi.me/v1/users/export?stream=true',
      expect.objectContaining({ method: 'GET' }),
    );
    expect(response.status).toBe(200);
    for (const [name, value] of Object.entries(headers)) {
      expect(response.headers.get(name)).toBe(value);
    }
    const firstChunk = new TextEncoder().encode('{"user":{}');
    upstream.enqueue(firstChunk);
    const reader = response.body!.getReader();
    expect((await reader.read()).value).toEqual(firstChunk);
    upstream.close();
  });

  it('passes binary image bodies through byte-for-byte', async () => {
    // PNG signature followed by bytes that are invalid UTF-8; a text round-trip
    // replaces them with U+FFFD and the browser can no longer decode the image.
    const png = new Uint8Array([
      0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0xff, 0xfe, 0x00, 0x80,
    ]);
    const fetchMock = vi.fn(
      async (_input: RequestInfo | URL, _init?: RequestInit) =>
        new Response(png, {
          headers: {
            'content-type': 'image/png',
            'cache-control': 'private, max-age=86400',
          },
        }),
    );
    vi.stubGlobal('fetch', fetchMock);

    const response = await GET(
      new Request(
        'https://app.example.com/api/proxy/v1/static-map?pins=37.7749%2C-122.4194&width=320&height=200',
        { headers: { Authorization: 'Bearer test-token' } },
      ),
    );

    expect(response.status).toBe(200);
    expect(response.headers.get('content-type')).toBe('image/png');
    expect(response.headers.get('cache-control')).toBe('private, max-age=86400');
    expect(new Uint8Array(await response.arrayBuffer())).toEqual(png);
    expect(String(fetchMock.mock.calls[0]?.[0])).toBe(
      'https://api.omi.me/v1/static-map?pins=37.7749%2C-122.4194&width=320&height=200',
    );
  });

  it('streams event-stream replies while the upstream is still sending', async () => {
    let upstream!: ReadableStreamDefaultController<Uint8Array>;
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        upstream = controller;
      },
    });
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async (_input: RequestInfo | URL, _init?: RequestInit) =>
          new Response(body, { headers: { 'content-type': 'text/event-stream' } }),
      ),
    );
    upstream.enqueue(new TextEncoder().encode('data: first\n\n'));

    const response = await POST(
      new Request('https://app.example.com/api/proxy/v2/messages', {
        method: 'POST',
        headers: {
          Authorization: 'Bearer test-token',
          'content-type': 'application/json',
        },
        body: JSON.stringify({ text: 'hi' }),
      }),
    );
    const reader = response.body!.getReader();
    const first = await reader.read();

    expect(response.headers.get('content-type')).toBe('text/event-stream');
    expect(new TextDecoder().decode(first.value)).toBe('data: first\n\n');
    upstream.close();
    expect((await reader.read()).done).toBe(true);
  }, 2000);

  it('refuses to forward a request without an Authorization header', async () => {
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);

    const response = await GET(
      new Request(
        'https://app.example.com/api/proxy/v1/static-map?pins=1%2C1&width=64&height=64',
      ),
    );

    expect(response.status).toBe(401);
    expect(fetchMock).not.toHaveBeenCalled();
  });
});

describe('conversation search connection resets', () => {
  const reset = Object.assign(new Error('socket closed'), { code: 'ECONNRESET' });
  function post(path = 'conversations/search', signal?: AbortSignal) {
    return POST(
      new Request('https://app.example.com/api/proxy/v1/' + path, {
        method: 'POST',
        headers: {
          Authorization: 'Bearer synthetic',
          'Content-Type': 'application/json',
        },
        body: '{"query":"sailboat"}',
        signal,
      }),
    );
  }

  it('replays the same read once after a reset before headers', async () => {
    const fetch = vi
      .fn()
      .mockRejectedValueOnce(reset)
      .mockResolvedValueOnce(Response.json({ items: [] }));
    vi.stubGlobal('fetch', fetch);
    const result = await post();
    expect(result.status).toBe(200);
    expect(await result.json()).toEqual({ items: [] });
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(fetch.mock.calls[1]).toEqual(fetch.mock.calls[0]);
  });

  it('stops after the second reset', async () => {
    const fetch = vi.fn().mockRejectedValue(reset);
    vi.stubGlobal('fetch', fetch);
    expect((await post()).status).toBe(500);
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it('never repeats writes, aborted requests, other errors or HTTP refusals', async () => {
    const controller = new AbortController();
    controller.abort();
    const fetch = vi
      .fn()
      .mockRejectedValueOnce(reset)
      .mockRejectedValueOnce(reset)
      .mockRejectedValueOnce(new TypeError('offline'))
      .mockResolvedValueOnce(Response.json({}, { status: 503 }));
    vi.stubGlobal('fetch', fetch);
    expect((await post('conversations')).status).toBe(500);
    expect((await post('conversations/search', controller.signal)).status).toBe(500);
    expect((await post()).status).toBe(500);
    expect((await post()).status).toBe(503);
    expect(fetch).toHaveBeenCalledTimes(4);
  });
});

describe('JSON cache policy', () => {
  async function cacheControl(path: string, body: unknown, status = 200) {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(Response.json(body, { status })));
    const response = await GET(
      new Request('https://app.example.com/api/proxy/' + path, {
        headers: { Authorization: 'Bearer synthetic' },
      }),
    );
    expect(response.status).toBe(status);
    return response.headers.get('cache-control');
  }

  it.each([
    [200, []],
    [200, [{ id: 'monthly_recurring', title: 'Monthly Recurring' }]],
    [500, { detail: 'boom' }],
  ])('never stores the per-user plan list (%s %j)', async (status, body) => {
    expect(await cacheControl('v1/app/plans', body, status)).toBe('private, no-store');
  });

  it.each(['v1/app-categories', 'v1/app-capabilities'])(
    'publicly caches only successful %s responses',
    async (path) => {
      expect(await cacheControl(path, [])).toBe(
        'public, max-age=3600, stale-while-revalidate=86400',
      );
      expect((await cacheControl(path, {}, 500)) ?? '').not.toContain('public');
    },
  );

  it('does not apply the public policy to other paths', async () => {
    expect((await cacheControl('v1/app/payment-plans', [])) ?? '').not.toContain(
      'public',
    );
  });
});
