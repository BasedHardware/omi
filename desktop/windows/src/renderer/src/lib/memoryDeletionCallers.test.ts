import { expect, it } from 'vitest'

const sources = import.meta.glob<string>(['../**/*.{ts,tsx}', '!../**/*.test.{ts,tsx}'], {
  query: '?raw',
  import: 'default',
  eager: true
})

// Only the person may delete a memory. Every file that can send a memory deletion is
// listed here with the button behind it, so a background job that starts deleting
// memories fails this test.
it('only screens where the person presses delete can delete memories', () => {
  const deletes =
    /omiApi\.delete\(\s*[`'"]\/v3\/memories|\bdeleteMemoriesPaced\(|\bmemoriesBulkDelete\(/
  const callers = Object.entries(sources)
    .filter(([path, code]) => !path.endsWith('.generated.ts') && deletes.test(code))
    .map(([path]) => path.replace(/^(\.\.\/|\.\/)/, ''))
    .sort()
  expect(callers).toEqual([
    'components/settings/tabs/AdvancedTab.tsx', // Settings > Advanced, asks first
    'hooks/useMemories.ts', // delete on one memory
    'memoriesBulk.ts', // the shared helper itself
    'pages/Memories.tsx' // delete selected
  ])
})
