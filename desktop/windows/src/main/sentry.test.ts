import { captureException } from '@sentry/electron/main'
import { expect, it, vi } from 'vitest'
import { captureError } from './sentry'

vi.mock('electron', () => ({ app: {} }))
vi.mock('@sentry/electron/main', () => ({ captureException: vi.fn() }))

it('tags database reports with SQLite codes only', () => {
  for (const code of ['SQLITE_CORRUPT_INDEX', 'SQLITE_ERROR: private phrase', 'private', 42]) {
    const error = Object.assign(new Error('private phrase'), { code })
    captureError(error, { area: 'db' })
    const tags =
      code === 'SQLITE_CORRUPT_INDEX' ? { area: 'db', sqlite_code: code } : { area: 'db' }
    expect(captureException).toHaveBeenLastCalledWith(error, { tags, extra: undefined })
  }
})
