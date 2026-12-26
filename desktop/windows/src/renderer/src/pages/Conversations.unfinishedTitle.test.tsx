// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

const getMock = vi.hoisted(() => vi.fn())
vi.mock('../lib/apiClient', () => ({ omiApi: { get: getMock } }))
vi.mock('../lib/firebase', () => ({ auth: { currentUser: null } }))

import { Conversations } from './Conversations'

afterEach(cleanup)

it('names unfinished recordings by start time and length, so no two read alike', async () => {
  const start = (minutesAgo: number): number => Date.now() - minutesAgo * 60_000
  const row = (id: string, minutesAgo: number, seconds: number): unknown => ({
    id,
    status: 'processing',
    created_at: new Date(start(minutesAgo)).toISOString(),
    started_at: new Date(start(minutesAgo)).toISOString(),
    finished_at: new Date(start(minutesAgo) + seconds * 1000).toISOString(),
    structured: { title: 'Transcribing…' }
  })
  getMock.mockImplementation(async (url: string) => ({
    data: url === '/v1/conversations' ? [row('a', 90, 330), row('b', 30, 42)] : []
  }))
  ;(window as unknown as { omi: unknown }).omi = {
    listLocalConversations: vi.fn(async () => []),
    listConversationFolders: vi.fn(async () => []),
    replaceConversationFolders: vi.fn(async () => {})
  }
  render(
    <MemoryRouter initialEntries={['/conversations']}>
      <Conversations />
    </MemoryRouter>
  )
  expect(await screen.findByText(/· 5m 30s$/)).toBeTruthy()
  expect(screen.getByText(/· 42s$/)).toBeTruthy()
  expect(screen.queryByText('Transcribing…')).toBeNull()
})
