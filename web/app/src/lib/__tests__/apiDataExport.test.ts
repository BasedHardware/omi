// @vitest-environment node
import { afterEach, describe, expect, it, vi } from 'vitest';
import { exportAllData } from '@/lib/api';

vi.mock('@/lib/firebase', () => ({ getIdToken: vi.fn(async () => 'test-token') }));

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('web data export', () => {
  it('reads chunks before EOF and preserves the original bytes in a complete download', async () => {
    const bytes = new TextEncoder().encode(
      '{\n  "name": "Zoë",\n  "export_complete": true\n}\n',
    );
    const readChunk = vi.fn();
    let upstream!: ReadableStreamDefaultController<Uint8Array>;
    const response = new Response(
      new ReadableStream<Uint8Array>(
        {
          start(controller) {
            upstream = controller;
          },
          pull: readChunk,
        },
        { highWaterMark: 0 },
      ),
      { headers: { 'Content-Type': 'application/json' } },
    );
    const blob = vi.spyOn(response, 'blob');
    const fetch = vi.fn().mockResolvedValue(response);
    vi.stubGlobal('fetch', fetch);
    const completed = vi.fn();
    const download = exportAllData().then((result) => {
      completed();
      return result;
    });

    await vi.waitFor(() => expect(readChunk).toHaveBeenCalledOnce());
    expect(fetch).toHaveBeenCalledWith('/api/proxy/v1/users/export?stream=true', {
      headers: { Authorization: 'Bearer test-token' },
    });
    upstream.enqueue(bytes.subarray(0, 16));
    upstream.enqueue(bytes.subarray(16, -4));
    upstream.enqueue(bytes.subarray(-4));
    await vi.waitFor(() => expect(readChunk).toHaveBeenCalledTimes(2));
    expect(completed).not.toHaveBeenCalled();
    upstream.close();

    const result = await download;
    expect(blob).not.toHaveBeenCalled();
    expect(result.type).toBe('application/json');
    expect(new Uint8Array(await result.arrayBuffer())).toEqual(bytes);
  });

  it.each([
    [200, '{"export_complete": true', 'incomplete'],
    [200, '{"export_complete": false}\n', 'incomplete'],
    [200, '{\n  "name": "Zoë",\n  "export_complete": true\n}\nmore', 'incomplete'],
    [204, null, 'failed'],
    [500, 'Server error', 'failed'],
    [504, null, 'timeout'],
  ])('rejects status %s with body %j as %s', async (status, body, reason) => {
    const log = vi.spyOn(console, 'error').mockImplementation(() => {});
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(body, { status })));

    await expect(exportAllData()).rejects.toMatchObject({
      name: 'DataExportError',
      status,
      reason,
    });
    expect(log.mock.calls).toEqual([
      [`GET /v1/users/export status=${status} export=${reason}`],
    ]);
  });

  it('reports a connection that breaks after HTTP 200 as an incomplete export', async () => {
    const log = vi.spyOn(console, 'error').mockImplementation(() => {});
    const body = new ReadableStream({
      pull(controller) {
        controller.error(new TypeError('connection interrupted'));
      },
    });
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(body)));

    await expect(exportAllData()).rejects.toMatchObject({
      name: 'DataExportError',
      status: 200,
      reason: 'incomplete',
    });
    expect(log.mock.calls).toEqual([
      ['GET /v1/users/export status=200 export=incomplete'],
    ]);
  });
});
