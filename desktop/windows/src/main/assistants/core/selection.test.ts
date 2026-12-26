import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { expect, it, vi } from 'vitest'
import { queryExclusions } from './queryExclusions'
import { updateInsightSettings } from '../../insight/state'
import { getPersistedRewindSettings, persistRewindSettings } from '../../rewind/rewindSettings'

const dir = mkdtempSync(join(tmpdir(), 'query-settings-'))
vi.mock('electron', () => ({ app: { getPath: () => dir } }))

it('keeps the active selection during a turn', () => {
  try {
    const insight = join(dir, 'insights.json')
    writeFileSync(insight, JSON.stringify({ denylist: ['Editor'] }))
    writeFileSync(join(dir, 'rewind-settings.json'), JSON.stringify({ excludedApps: ['Notes'] }))
    expect(queryExclusions()).toEqual(expect.arrayContaining(['Editor', 'Notes', 'Bitwarden']))
    updateInsightSettings({ notificationStyle: 'native' })
    expect(JSON.parse(readFileSync(insight, 'utf8')).denylist).toEqual(['Editor'])
    persistRewindSettings({ ...getPersistedRewindSettings(), excludedApps: ['Calendar'] })
    expect(queryExclusions()).toContain('Calendar')
    expect(queryExclusions()).not.toContain('Notes')
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})
