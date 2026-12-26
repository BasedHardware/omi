import { expect, it, vi } from 'vitest';
import { cacheMemories } from '@/lib/indexeddb';
import type { Memory } from '@/types/conversation';

const put = vi.hoisted(() => vi.fn());

vi.mock('idb', () => ({
  openDB: async () => ({
    transaction: () => ({
      objectStore: () => ({ getAll: async () => [], delete: vi.fn(), put }),
      done: Promise.resolve(),
    }),
  }),
}));

it('never saves an owner-only memory in the browser', async () => {
  await cacheMemories(
    [
      { id: 'plain', content: 'Prefers morning meetings' },
      { id: 'own', content: 'Allergic to penicillin', owner_only: true },
    ] as Memory[],
    { ownerId: 'owner-a', backendScope: 'https://backend-a' },
  );
  expect(JSON.stringify(put.mock.calls)).toContain('Prefers morning meetings');
  expect(JSON.stringify(put.mock.calls)).not.toContain('penicillin');
});
