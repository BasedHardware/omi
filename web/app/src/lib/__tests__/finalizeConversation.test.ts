import type { User } from 'firebase/auth';
import { afterEach, expect, it, vi } from 'vitest';
import { finalizeConversationById } from '@/lib/api';
import { setCacheOwner } from '@/lib/cache';

vi.mock('@/lib/firebase', () => ({ getIdToken: async () => 'current-token' }));
vi.mock('@/lib/clientDevice', () => ({ getWebDeviceIdHash: async () => null }));

afterEach(() => vi.unstubAllGlobals());

it('finalizes with the token of the account that recorded', async () => {
  const fetchMock = vi.fn(async (_url: string, _init: RequestInit) => {
    setCacheOwner('third'); // the sign-in may change again before the answer
    return Response.json({ conversation: { id: 'recorded' } });
  });
  vi.stubGlobal('fetch', fetchMock);
  setCacheOwner('first');
  setCacheOwner('second');
  const owner = { uid: 'first', getIdToken: async () => 'first-token' } as User;

  const result = await finalizeConversationById('recorded', owner);

  expect(result).toMatchObject({ conversation: { id: 'recorded' } });
  const headers = new Headers(fetchMock.mock.calls[0][1].headers);
  expect(headers.get('Authorization')).toBe('Bearer first-token');
});
