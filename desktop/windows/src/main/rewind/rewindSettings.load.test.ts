// The settings are read before anyone can save them back.
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'fs'
import { tmpdir } from 'os'
import { join } from 'path'
import { afterEach, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({ dir: '' }))
vi.mock('electron', () => ({
  app: { getPath: () => h.dir },
  powerMonitor: { on: vi.fn(), isOnBatteryPower: () => false },
  nativeImage: {},
  BrowserWindow: { getAllWindows: () => [] }
}))
vi.mock('../usage/nativeForeground', () => ({}))
vi.mock('../ocr/helperProcess', () => ({ helperProcess: {} }))
vi.mock('../ipc/db', () => ({}))
vi.mock('./ocrPersist', () => ({}))
vi.mock('./ocrService', () => ({}))

import { getRewindSettings, updateRewindSettings } from './captureService'

afterEach(() => rmSync(h.dir, { recursive: true, force: true }))

it('keeps the saved choices when one setting is changed before capture starts', () => {
  h.dir = mkdtempSync(join(tmpdir(), 'omi-rewind-settings-'))
  const file = join(h.dir, 'rewind-settings.json')
  writeFileSync(file, JSON.stringify({ captureEnabled: false, excludedApps: ['Bank'] }))
  updateRewindSettings({ ...getRewindSettings(), retentionDays: 30 })
  expect(JSON.parse(readFileSync(file, 'utf-8'))).toMatchObject({
    captureEnabled: false,
    excludedApps: ['Bank'],
    retentionDays: 30
  })
})
