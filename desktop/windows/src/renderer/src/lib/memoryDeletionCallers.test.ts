import { expect, it } from 'vitest'

const sources = import.meta.glob<string>(
  [
    '../**/*.{ts,tsx}',
    '../../../main/**/*.{ts,tsx}',
    '../../../preload/**/*.{ts,tsx}',
    '!**/*.test.{ts,tsx}'
  ],
  { query: '?raw', import: 'default', eager: true }
)

// A file can delete a memory when it calls a delete helper (ours or one of the generated
// client), or when it names the memories route and sends a delete request in one of the
// forms below.
const HELPERS = /\b(deleteMemory|deleteMemories\w*|delete_memor\w*)\b/
const ROUTE = /\/v3\/memories/
const DELETE_REQUEST = /\b\w*api\s*\.\s*delete\b|['"`]delete['"`]/i

const canDeleteMemories = (code: string): boolean => {
  const live = code.replace(/^\s*(\/\/|\*|\/\*).*$/gm, '')
  return HELPERS.test(live) || (ROUTE.test(live) && DELETE_REQUEST.test(live))
}

it.each([
  'omiApi.delete(`/v3/memories/${id}`)',
  'omiApi.delete<void>(`/v3/memories/${id}`)',
  "const path = '/v3/memories/' + id\nvoid omiApi.delete(path)",
  "net.fetch(`${base}/v3/memories/${id}`, { method: 'DELETE' })",
  "authed('/v3/memories/' + id, 'DELETE')",
  'omiApi\n  .delete(`/v3/memories/${id}`)',
  "void delete_memories_v3_memories_delete({ scope: 'all' }, headers)",
  'const { deleteMemory } = useMemories()'
])('notices %s', (code) => {
  expect(canDeleteMemories(code)).toBe(true)
})

// Only the person may delete a memory. Every file that can send a memory deletion is
// listed here with the button behind it, so a background job in another file that starts
// deleting memories fails this test. A new job inside a listed file is not noticed.
it('only screens where the person presses delete can delete memories', () => {
  const callers = Object.entries(sources)
    .filter(([path, code]) => !path.endsWith('.generated.ts') && canDeleteMemories(code))
    .map(([path]) => path.replace(/^(\.\.\/)+|^\.\//, ''))
    .sort()
  expect(callers).toEqual([
    'hooks/useMemories.ts', // delete on one memory
    'memoriesBulk.ts', // the shared helper itself
    'pages/Memories.tsx' // delete one or the selected ones
  ])
})
