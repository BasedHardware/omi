import { beforeEach, describe, expect, it, vi } from 'vitest';

const { getIdToken } = vi.hoisted(() => ({ getIdToken: vi.fn() }));
const { getWebDeviceIdHash } = vi.hoisted(() => ({ getWebDeviceIdHash: vi.fn() }));

vi.mock('@/lib/firebase', () => ({ getIdToken }));
vi.mock('@/lib/clientDevice', () => ({ getWebDeviceIdHash }));

import {
  createMemory,
  findMemoriesByIds,
  getMemories,
  getMemoriesPage,
  updateMemoryContent,
} from '@/lib/api';

describe('getMemories ledger boundary', () => {
  beforeEach(() => {
    getIdToken.mockResolvedValue('test-token');
    getWebDeviceIdHash.mockResolvedValue(null);
    vi.unstubAllGlobals();
  });

  it('sends edited text in the body, not in the address', async () => {
    const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) =>
      Response.json({ status: 'ok' }),
    );
    vi.stubGlobal('fetch', fetchMock);

    await updateMemoryContent('m1', 'synthetic edit');

    const [address, init] = fetchMock.mock.calls[0];
    expect(String(address)).toMatch(/\/v3\/memories\/m1$/);
    expect(init?.method).toBe('PATCH');
    expect(JSON.parse(String(init?.body))).toEqual({ value: 'synthetic edit' });
  });

  it('normalizes malformed/future rows at the used API consumer without dropping text rows', async () => {
    const fetchMock = vi.fn<
      (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>
    >(
      async (_input?: RequestInfo | URL, _init?: RequestInit) =>
        new Response(
          JSON.stringify([
            {
              id: 'legacy',
              uid: 'web-user-1',
              content: 'Legacy text',
              created_at: '2026-08-23T00:00:00Z',
              updated_at: '2026-08-23T00:00:00Z',
              layer: 'long_term',
            },
            {
              id: 'future',
              uid: 'web-user-1',
              content: 'Future text',
              created_at: '2026-08-23T00:00:00Z',
              updated_at: '2026-08-23T00:00:00Z',
              layer: 'long_term',
              ledger_schema_version: 'knowledge_ledger.v2',
              kind: 'fact',
              slot: 'future-slot',
              body: 'future-body',
              trigger_condition: { unsupported: true },
              intent_backed: true,
              curation_weight: 3,
              write_reason: 'direct_user_statement',
              subject_entity_id: 'user-1',
              evidence: [
                null,
                { evidence_id: 'future-evidence' },
                {
                  evidence_id: 'future-evidence',
                  independence_group: 'future-group',
                  extra: true,
                },
              ],
            },
            { id: 'bad', uid: 'web-user-1', content: '   ' },
          ]),
          { headers: { 'content-type': 'application/json' } },
        ),
    );
    vi.stubGlobal('fetch', fetchMock);

    const memories = await getMemories();

    expect(memories).toHaveLength(2);
    expect(memories.map((memory) => memory.content)).toEqual([
      'Legacy text',
      'Future text',
    ]);
    expect(memories[0]).not.toHaveProperty('kind');
    expect(memories[1]).not.toHaveProperty('kind');
    expect(memories[1].evidence).toEqual([
      { evidence_id: 'future-evidence', independence_group: 'future-group', extra: true },
    ]);
    for (const field of [
      'kind',
      'slot',
      'body',
      'trigger_condition',
      'intent_backed',
      'curation_weight',
      'write_reason',
      'subject_entity_id',
    ]) {
      expect(memories[1]).not.toHaveProperty(field);
    }
  });

  it('reads the standard memory list and retains pagination receipts', async () => {
    const fetchMock = vi.fn<
      (input: RequestInfo | URL, init?: RequestInit) => Promise<Response>
    >(
      async () =>
        new Response(
          JSON.stringify([
            {
              id: 'current',
              uid: 'web-user-1',
              content: 'Current text',
              created_at: '2026-08-23T00:00:00Z',
              updated_at: '2026-08-23T00:00:00Z',
            },
          ]),
          {
            headers: {
              'content-type': 'application/json',
              'X-Omi-Memory-Next-Cursor': 'next-page',
            },
          },
        ),
    );
    vi.stubGlobal('fetch', fetchMock);

    const page = await getMemoriesPage({ limit: 25 });

    expect(String(fetchMock.mock.calls[0]?.[0])).toContain(
      '/v3/memories?limit=25&offset=0',
    );
    expect(page).toMatchObject({
      nextCursor: 'next-page',
      truncated: false,
    });
    expect(page).not.toHaveProperty('beliefEnabled');
    expect(page.memories[0]).not.toHaveProperty('currency_band');
  });

  it('normalizes the actual createMemory response before returning it', async () => {
    const fetchMock = vi.fn(
      async () =>
        new Response(
          JSON.stringify({
            id: 'created',
            uid: 'web-user-1',
            content: 'Created text',
            created_at: '2026-08-23T00:00:00Z',
            updated_at: '2026-08-23T00:00:00Z',
            ledger_schema_version: 'knowledge_ledger.v1',
            kind: 'fact',
            slot: 'preferred_name',
            body: 'wrong kind',
            trigger_condition: { wrong: true },
            curation_weight: '3',
            intent_backed: 'true',
            evidence: [
              { evidence_id: 'created-evidence', independence_group: 'created-group' },
            ],
          }),
          { headers: { 'content-type': 'application/json' } },
        ),
    );
    vi.stubGlobal('fetch', fetchMock);

    const memory = await createMemory({ content: 'Created text' });

    expect(memory).toMatchObject({
      id: 'created',
      content: 'Created text',
      kind: 'fact',
      slot: 'preferred_name',
      evidence: [
        { evidence_id: 'created-evidence', independence_group: 'created-group' },
      ],
    });
    expect(memory).not.toHaveProperty('body');
    expect(memory).not.toHaveProperty('trigger_condition');
    expect(memory).not.toHaveProperty('curation_weight');
    expect(memory).not.toHaveProperty('intent_backed');
  });
});

describe('memories only their owner can see', () => {
  const row = (extra: Record<string, unknown>) => ({
    id: 'memory-1',
    uid: 'web-user-1',
    content: 'Allergic to penicillin',
    created_at: '2026-08-23T00:00:00Z',
    updated_at: '2026-08-23T00:00:00Z',
    layer: 'long_term',
    ...extra,
  });
  const serve = (rows: unknown[]) => {
    const fetchMock = vi.fn<(input: RequestInfo | URL) => Promise<Response>>(
      async () =>
        new Response(JSON.stringify(rows), {
          headers: { 'content-type': 'application/json' },
        }),
    );
    vi.stubGlobal('fetch', fetchMock);
    return () => new URL(String(fetchMock.mock.calls[0][0]), 'https://x').searchParams;
  };

  beforeEach(() => {
    getIdToken.mockResolvedValue('test-token');
    getWebDeviceIdHash.mockResolvedValue(null);
  });

  it('asks only when told to, on every page, and keeps the mark', async () => {
    const query = serve([row({ owner_only: true })]);
    const page = await getMemoriesPage({ cursor: 'next', includeOwnSensitive: true });
    expect(query().get('include_own_sensitive')).toBe('true');
    expect(query().get('cursor')).toBe('next');
    expect(page.memories[0].owner_only).toBe(true);
  });

  it('reads an old server, which ignores the question and sends no mark', async () => {
    serve([row({})]);
    const page = await getMemoriesPage({ includeOwnSensitive: true });
    expect(page.memories[0].content).toBe('Allergic to penicillin');
    expect(page.memories[0]).not.toHaveProperty('owner_only');
  });

  it('other readers of the same route send the old request', async () => {
    const plain = serve([]);
    await getMemories();
    expect(plain().toString()).toBe('limit=100&offset=0');
    const byId = serve([]);
    await findMemoriesByIds(['memory-1']);
    expect(byId().toString()).toBe('limit=500&offset=0');
  });
});

it('sends an edited memory in the body, never in the address', async () => {
  const fetchMock = vi.fn().mockResolvedValue(
    new Response(JSON.stringify({ status: 'ok' }), {
      headers: { 'content-type': 'application/json' },
    }),
  );
  vi.stubGlobal('fetch', fetchMock);

  await updateMemoryContent('memory-1', 'Allergic to penicillin & latex');

  const [url, init] = fetchMock.mock.calls[0];
  expect(String(url)).toMatch(/\/v3\/memories\/memory-1$/);
  expect(init.method).toBe('PATCH');
  expect(JSON.parse(init.body)).toEqual({ value: 'Allergic to penicillin & latex' });
});
