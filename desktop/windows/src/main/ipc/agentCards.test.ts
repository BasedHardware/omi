import { beforeEach, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  owner: 'a',
  send: vi.fn(),
  emit: null as ((event: Record<string, unknown>) => void) | null,
  card: { chatId: 'default', record: { turnId: 't', createdAtMs: 1, block: {} } }
}))
vi.mock('electron', () => ({
  ipcMain: { handle: vi.fn() },
  BrowserWindow: {
    getAllWindows: () => [{ isDestroyed: () => false, webContents: { send: h.send } }]
  }
}))
vi.mock('../agentKernel/controlPlane', () => ({
  controlPlaneOwnerId: () => h.owner,
  getAgentRuntimeKernel: () => ({
    subscribe: (fn: (event: Record<string, unknown>) => void) => (h.emit = fn),
    materializeAgentSpawnCard: () => h.card,
    materializeAgentCompletionCard: () => h.card,
    sweepOrphanedAgentCompletionCards: () => [],
    executionPolicyForSession: (id: string) => ({ ownerId: id === 'session-a' ? 'a' : 'b' })
  })
}))

import { registerAgentCardHandlers } from './agentCards'

beforeEach(() => {
  h.send.mockClear()
  h.owner = 'a'
  registerAgentCardHandlers()
})

it.each(['run.queued', 'run.succeeded'])('shows a %s card only to its owner', (type) => {
  h.emit!({ type, runId: 'r', sessionId: 'session-a' })
  expect(h.send).toHaveBeenCalledTimes(1)
  h.owner = 'b'
  h.emit!({ type, runId: 'r', sessionId: 'session-a' })
  expect(h.send).toHaveBeenCalledTimes(1)
})
