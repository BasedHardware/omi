import { describe, it, expect } from 'vitest'
import { formatContextBlock, GUARD_LINE, CONTEXT_BUDGET } from './localAgentProtocol'

describe('formatContextBlock', () => {
  it('returns empty string when there is nothing to show (short-circuit)', () => {
    expect(formatContextBlock([])).toBe('')
    expect(formatContextBlock([{ heading: 'X', items: [] }])).toBe('')
  })

  it('renders sections, omits empty ones, and appends the guard line', () => {
    const out = formatContextBlock([
      { heading: 'Projects', items: ['omi-windows: Electron app'] },
      { heading: 'Empty', items: [] }
    ])
    expect(out).toContain('Local context:')
    expect(out).toContain('Projects:')
    expect(out).toContain('- omi-windows: Electron app')
    expect(out).not.toContain('Empty:')
    expect(out.endsWith(GUARD_LINE)).toBe(true)
  })

  it('truncates the body to the budget but still appends the guard line', () => {
    const items = Array.from({ length: 500 }, (_, i) => `item-${i} ${'x'.repeat(40)}`)
    const out = formatContextBlock([{ heading: 'Files', items }])
    expect(out.length).toBeLessThanOrEqual(CONTEXT_BUDGET + GUARD_LINE.length + 4)
    expect(out.endsWith(GUARD_LINE)).toBe(true)
  })
})
