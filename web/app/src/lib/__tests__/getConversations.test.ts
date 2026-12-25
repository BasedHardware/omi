import { beforeEach, describe, expect, it, vi } from 'vitest';

const { getIdToken } = vi.hoisted(() => ({ getIdToken: vi.fn() }));
const { getWebDeviceIdHash } = vi.hoisted(() => ({ getWebDeviceIdHash: vi.fn() }));

vi.mock('@/lib/firebase', () => ({ getIdToken }));
vi.mock('@/lib/clientDevice', () => ({ getWebDeviceIdHash }));

import { getConversations, getFolders } from '@/lib/api';

describe('getConversations', () => {
  beforeEach(() => {
    getIdToken.mockResolvedValue('test-token');
    getWebDeviceIdHash.mockResolvedValue(null);
    vi.unstubAllGlobals();
  });

  it('asks the server for starred conversations only when starred is set', async () => {
    const fetchMock = vi.fn<
      (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>
    >(
      async () => new Response('[]', { headers: { 'content-type': 'application/json' } }),
    );
    vi.stubGlobal('fetch', fetchMock);

    await getConversations({ starred: true });
    await getConversations();

    const [starredUrl, allUrl] = fetchMock.mock.calls.map(
      ([input]) => new URL(String(input), 'http://localhost'),
    );
    expect(starredUrl.pathname).toBe('/api/proxy/v1/conversations');
    expect(starredUrl.searchParams.get('starred')).toBe('true');
    expect(allUrl.searchParams.has('starred')).toBe(false);
  });

  it('reports the page headers the proxy forwards', async () => {
    const upstream = {
      'content-type': 'application/json',
      'X-Omi-Conversation-Page-Size': '200',
      'X-Omi-Has-More': 'true',
    };
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('[]', { headers: upstream })),
    );
    const { GET } = await import('@/app/api/proxy/[...path]/route');
    const forwarded = await GET(
      new Request('http://localhost/api/proxy/v1/conversations', {
        headers: { Authorization: 'Bearer test' },
      }) as never,
    );
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => forwarded),
    );

    const onPage = vi.fn();
    await getConversations({ onPage });
    expect(onPage).toHaveBeenCalledWith({
      storageRows: 200,
      hasMore: true,
      truncated: false,
    });
  });

  it('says when the server stopped early', async () => {
    const answer = new Response('[]', {
      headers: { 'content-type': 'application/json', 'X-Omi-List-Truncated': 'true' },
    });
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => answer),
    );
    const onPage = vi.fn();
    await getConversations({ onPage });
    expect(onPage).toHaveBeenCalledWith({
      storageRows: 0,
      hasMore: true,
      truncated: true,
    });
  });

  it('throws when folders cannot be read, instead of answering that there are none', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('{}', { status: 503 })),
    );
    await expect(getFolders()).rejects.toThrow();
  });
});
