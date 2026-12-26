// Signing out in the middle of replies frees every worker for the next account.
import { EventEmitter } from 'node:events'
import { PassThrough } from 'node:stream'
import { spawn } from 'child_process'
import { expect, it, vi } from 'vitest'
import { AdapterWorkerPool } from '../agentKernel/workerPool'
import { PiMonoAdapter } from './piMono'
import { configurePiMonoSession, registerPiMonoAdapter } from './piMonoSession'

vi.mock('child_process', async (original) => ({
  ...(await original<object>()),
  spawn: vi.fn(() =>
    Object.assign(new EventEmitter(), {
      stdin: new PassThrough(),
      stdout: new PassThrough(),
      stderr: new PassThrough(),
      kill: vi.fn(),
      pid: 1
    })
  )
}))

it('gives the next account a worker after a sign-out with every worker busy', async () => {
  const session = (token: string): object => ({ token, desktopApiBase: 'https://desktop.example' })
  configurePiMonoSession(session('a'))
  const pool = new AdapterWorkerPool(() => {
    const harness = new PiMonoAdapter(
      { authToken: 'a' },
      { piPath: '/pi', extensionPath: '/ext', nodeBin: '/node' }
    )
    registerPiMonoAdapter(harness)
    return { adapterId: 'pi-mono', capabilities: { requiresPinnedWorker: false }, harness } as never
  }, 2)
  const prompting = ['a1', 'a2'].map((id) =>
    pool.runExclusiveQueued(undefined, id, async (worker) => {
      const { harness } = worker.adapter as unknown as { harness: PiMonoAdapter }
      const sessionId = await harness.createSession({ cwd: '/' } as never)
      const text = [{ type: 'text', text: id }] as never
      return harness.sendPrompt(
        sessionId,
        text,
        [],
        'ask',
        () => {},
        async () => ''
      )
    })
  )
  const settled = Promise.allSettled(prompting)
  await vi.waitFor(() => expect(spawn).toHaveBeenCalledTimes(2))
  await new Promise((r) => setTimeout(r, 50))

  configurePiMonoSession(null)
  expect((await settled).map((r) => r.status)).toEqual(['rejected', 'rejected'])
  configurePiMonoSession(session('b'))
  expect(await pool.runExclusiveQueued(undefined, 'b1', async () => 'started')).toBe('started')
})
