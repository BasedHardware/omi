import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'

test('malformed host frames stay out of stderr', () => {
  const source = readFileSync(new URL('../src/main/agentKernel/omi-mcp-entry.mjs', import.meta.url), 'utf8')
  assert.doesNotMatch(source, /logErr\([^\n]*\bline\b/)
})
