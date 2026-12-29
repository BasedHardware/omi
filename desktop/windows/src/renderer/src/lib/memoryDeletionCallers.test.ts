import { expect, it } from 'vitest'

const sources = import.meta.glob<string>(
  ['../**/*.{ts,tsx}', '../../../main/**/*.{ts,tsx}', '!**/*.test.{ts,tsx}'],
  { query: '?raw', import: 'default', eager: true }
)

// A file can delete a memory when it calls one of the delete helpers, or when it names
// the memories route and sends a delete request in any form (typed call, path in a
// variable, plain fetch).
const HELPERS = /\b(deleteMemory|deleteMemoriesPaced|memoriesBulkDelete|bulkDeleteMemories)\b/
const ROUTE = /\/v3\/memories/
const DELETE_REQUEST = /\b\w*api\.delete\b|method:\s*['"`]delete['"`]/i

const canDeleteMemories = (code: string): boolean => {
  const live = code.replace(/^\s*(\/\/|\*|\/\*).*$/gm, '')
  return HELPERS.test(live) || (ROUTE.test(live) && DELETE_REQUEST.test(live))
}

it.each([
  'omiApi.delete(`/v3/memories/${id}`)',
  'omiApi.delete<void>(`/v3/memories/${id}`)',
  "const path = '/v3/memories/' + id\nvoid omiApi.delete(path)",
  "net.fetch(`${base}/v3/memories/${id}`, { method: 'DELETE' })",
  'const { deleteMemory } = useMemories()'
])('notices %s', (code) => {
  expect(canDeleteMemories(code)).toBe(true)
})

// Only the person may delete a memory. Every file that can send a memory deletion is
// listed here with the button behind it, so a background job in another file that starts
// deleting memories fails this test.
it('only screens where the person presses delete can delete memories', () => {
  const callers = Object.entries(sources)
    .filter(([path, code]) => !path.endsWith('.generated.ts') && canDeleteMemories(code))
    .map(([path]) => path.replace(/^(\.\.\/)+|^\.\//, ''))
    .sort()
  expect(callers).toEqual([
    'components/settings/tabs/AdvancedTab.tsx', // Settings > Advanced, asks first
    'hooks/useMemories.ts', // delete on one memory
    'main/ipc/memoryCleanup.ts', // sends what Settings > Advanced asked for
    'main/memoryCleanup/bulkDelete.ts', // the helper behind it
    'memoriesBulk.ts', // the shared helper itself
    'pages/Memories.tsx' // delete one or the selected ones
  ])
})
