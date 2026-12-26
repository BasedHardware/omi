import { readFileSync } from 'node:fs'
import { expect, it } from 'vitest'

it('keeps malformed host frames out of stderr', () => {
  const source = readFileSync(new URL('../src/main/agentKernel/omi-mcp-entry.mjs', import.meta.url), 'utf8')
  expect(source).not.toMatch(/logErr\([^\n]*\bline\b/)
})
