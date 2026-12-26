import { AxiosError, type InternalAxiosRequestConfig } from 'axios'
import { afterEach, expect, it, vi } from 'vitest'

vi.mock('../firebase', () => ({
  auth: { authStateReady: async () => {}, currentUser: null }
}))
vi.mock('../authSession', () => ({ refreshIdToken: vi.fn(), forceReauth: vi.fn() }))
vi.mock('../analytics', () => ({ trackEvent: vi.fn() }))
vi.mock('../clientDevice', () => ({ getWindowsDeviceIdHash: async () => 'device' }))

import { omiApi } from '../apiClient'
import { deleteCloudConversation, setConversationTitle } from './mutations'

const adapter = omiApi.defaults.adapter
afterEach(() => {
  omiApi.defaults.adapter = adapter
})

/** Records what leaves the real client; answers with the given statuses in turn. */
function serve(...statuses: number[]): Array<[string, string, unknown]> {
  const sent: Array<[string, string, unknown]> = []
  omiApi.defaults.adapter = async (config: InternalAxiosRequestConfig) => {
    sent.push([config.method!, config.url!, config.headers.get('X-Delete-Intent')])
    const response = {
      data: null,
      status: statuses.shift()!,
      statusText: '',
      headers: { 'retry-after': '0.001' },
      config
    }
    if (response.status < 400) return response
    throw new AxiosError('failed', undefined, config, null, response)
  }
  return sent
}

it('marks a delete the person asked for, also when it is retried', async () => {
  const sent = serve(429, 204)
  await deleteCloudConversation('c1')
  const request = ['delete', '/v1/conversations/c1?cascade=true', 'person']
  expect(sent).toEqual([request, request])
})

it('does not mark other requests', async () => {
  const sent = serve(200)
  await setConversationTitle('c1', 'New title')
  expect(sent[0][2]).toBeUndefined()
})
