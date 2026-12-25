// The search box's side of Rewind semantic search: what it sends (the query's own
// words, only while stored vectors remain) and how it degrades to keyword-only.
//
// DB + network are mocked: the real `ipc/db` pulls in better-sqlite3 (Electron ABI,
// won't load under plain-node vitest) and the real client imports `electron`.
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { RewindFrame } from '../../shared/types'

const db = vi.hoisted(() => ({
  hasRewindEmbeddings: vi.fn(() => true),
  searchRewindEmbeddings: vi.fn(async () => [] as { frameId: number; similarity: number }[]),
  rewindFramesByIds: vi.fn(() => [] as RewindFrame[])
}))
const client = vi.hoisted(() => ({ embedBatch: vi.fn(), embedOne: vi.fn() }))

vi.mock('../ipc/db', () => db)
vi.mock('./embeddingClient', () => client)

import {
  __resetRewindEmbeddingForTests,
  configureRewindEmbedSession,
  embedRewindQuery,
  rewindVectorHits
} from './embeddingService'

const SESSION = { desktopApiBase: 'https://desktop.example', token: 'tok' }

beforeEach(() => {
  vi.clearAllMocks()
  db.hasRewindEmbeddings.mockReturnValue(true)
  client.embedOne.mockReset()
  __resetRewindEmbeddingForTests()
  vi.spyOn(console, 'warn').mockImplementation(() => {})
})

describe('rewindVectorHits', () => {
  it('sends the query and returns the stored frames it matches', async () => {
    client.embedOne.mockResolvedValue(new Float32Array(3072))
    db.searchRewindEmbeddings.mockResolvedValue([
      { frameId: 2, similarity: 0.9 },
      { frameId: 7, similarity: 0.8 } // frame already gone
    ])
    const frame = { id: 2 } as RewindFrame
    db.rewindFramesByIds.mockReturnValue([frame])
    configureRewindEmbedSession(SESSION)
    expect(await rewindVectorHits('invoice', 50)).toEqual([{ frame, similarity: 0.9 }])
    expect(client.embedOne).toHaveBeenCalledWith(SESSION, 'invoice', 'RETRIEVAL_QUERY')
    expect(client.embedBatch).not.toHaveBeenCalled()
  })

  it('keeps the query on the PC once no stored vectors are left', async () => {
    db.hasRewindEmbeddings.mockReturnValue(false)
    configureRewindEmbedSession(SESSION)
    expect(await rewindVectorHits('invoice', 50)).toEqual([])
    expect(client.embedOne).not.toHaveBeenCalled()
  })

  it('never throws into keyword search', async () => {
    client.embedOne.mockResolvedValue(new Float32Array(3072))
    db.searchRewindEmbeddings.mockRejectedValue(new Error('db locked'))
    configureRewindEmbedSession(SESSION)
    expect(await rewindVectorHits('invoice', 50)).toEqual([])
  })
})

describe('embedRewindQuery', () => {
  it('embeds a query with the asymmetric RETRIEVAL_QUERY task type', async () => {
    client.embedOne.mockResolvedValue(new Float32Array(3072))
    configureRewindEmbedSession(SESSION)

    const result = await embedRewindQuery('what did I read about vectors')
    expect(result).toBeInstanceOf(Float32Array)
    expect(client.embedOne.mock.calls[0][2]).toBe('RETRIEVAL_QUERY')
  })

  // Every degraded path returns null so the caller silently falls back to
  // keyword-only results — semantic search must never break search.
  it('returns null (never throws) when signed out, blank, or the API fails', async () => {
    expect(await embedRewindQuery('query')).toBeNull() // no session

    configureRewindEmbedSession(SESSION)
    expect(await embedRewindQuery('   ')).toBeNull() // nothing to embed
    expect(client.embedOne).not.toHaveBeenCalled()

    client.embedOne.mockRejectedValue(new Error('proxy down'))
    expect(await embedRewindQuery('query')).toBeNull() // API failure

    client.embedOne.mockResolvedValue(new Float32Array(8)) // wrong dimension
    expect(await embedRewindQuery('query')).toBeNull()
  })

  it('retries a 401 query embed after pulling a fresh token', async () => {
    const { setTokenRefresher } = await import('../assistants/core/session')
    configureRewindEmbedSession(SESSION)
    setTokenRefresher(async () => ({
      apiBase: 'https://api.example',
      desktopApiBase: 'https://desktop.example',
      token: 'fresh-tok'
    }))
    client.embedOne
      .mockRejectedValueOnce(new Error('embedding proxy request failed (status 401)'))
      .mockResolvedValueOnce(new Float32Array(3072))
    try {
      const result = await embedRewindQuery('what did I read')
      expect(result).toBeInstanceOf(Float32Array)
      expect(client.embedOne).toHaveBeenCalledTimes(2)
      expect(client.embedOne.mock.calls[1][0]).toMatchObject({ token: 'fresh-tok' })
    } finally {
      setTokenRefresher(null)
    }
  })

  it('does not resurrect a signed-out session with a pull that finished late', async () => {
    const { setTokenRefresher } = await import('../assistants/core/session')
    configureRewindEmbedSession(SESSION)
    let resolvePull!: (
      v: {
        apiBase: string
        desktopApiBase: string
        token: string
      } | null
    ) => void
    const pullStarted = new Promise<void>((started) => {
      setTokenRefresher(
        () =>
          new Promise((r) => {
            resolvePull = r
            started()
          })
      )
    })
    client.embedOne.mockRejectedValueOnce(new Error('embedding proxy request failed (status 401)'))
    try {
      const pending = embedRewindQuery('what did I read')
      await pullStarted
      configureRewindEmbedSession(null)
      resolvePull({
        apiBase: 'https://api.example',
        desktopApiBase: 'https://desktop.example',
        token: 'late-tok'
      })
      expect(await pending).toBeNull()
      expect(await embedRewindQuery('again')).toBeNull()
    } finally {
      resolvePull?.(null)
      setTokenRefresher(null)
    }
  })
})
