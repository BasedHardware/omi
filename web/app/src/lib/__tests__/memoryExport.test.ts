import { afterEach, expect, it, vi } from 'vitest';
import { copyMemoriesToClipboard, downloadMemories } from '@/lib/memoryExport';
import type { Memory } from '@/types/conversation';

const memories = [
  { id: 'plain', content: 'Prefers morning meetings', category: 'system' },
  { id: 'own', content: 'Allergic to penicillin', category: 'system', owner_only: true },
] as Memory[];

afterEach(() => vi.unstubAllGlobals());

it('copies ordinary memories and leaves owner-only ones out', async () => {
  const writeText = vi.fn();
  vi.stubGlobal('navigator', { clipboard: { writeText } });
  await copyMemoriesToClipboard(memories);
  expect(writeText.mock.calls[0][0]).toContain('Prefers morning meetings');
  expect(writeText.mock.calls[0][0]).not.toContain('penicillin');
});

it.each(['csv', 'json', 'markdown'] as const)(
  'leaves owner-only memories out of a %s file',
  (format) => {
    const written: string[] = [];
    vi.stubGlobal(
      'Blob',
      class {
        constructor(parts: string[]) {
          written.push(...parts);
        }
      },
    );
    vi.stubGlobal('URL', { createObjectURL: () => 'blob:x', revokeObjectURL: vi.fn() });
    downloadMemories(memories, format);
    expect(written.join()).toContain('Prefers morning meetings');
    expect(written.join()).not.toContain('penicillin');
  },
);
