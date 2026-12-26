import { expect, it } from 'vitest'

const sources = import.meta.glob<string>(
  [
    '../**/*.{ts,tsx}',
    '../../../main/**/*.{ts,tsx}',
    '../../../preload/**/*.{ts,tsx}',
    '!**/*.test.{ts,tsx}'
  ],
  { query: '?raw', import: 'default', eager: true }
)

// A place that can delete memories: a call of a delete helper (ours, a generated one, or the
// one that deletes a conversation together with its memories), or a delete request that names
// memories or takes its path from a constant. In a file that names the memories route, every
// delete request counts.
const HELPER = /\b(?:deleteMemory|deleteMemories\w*|delete_memor\w*|deleteCloudConversation)\b/
const HELPER_CALL = new RegExp(HELPER.source + /\s*\(/.source, 'g')
const TO_MEMORIES =
  /\.\s*delete\s*(?:<[^>]*>)?\(\s*(?:[`'"][^`'"]*(?:memories|\$\{[A-Z_]+\})|[A-Z_]{3,}\b)/g
const ANY_REQUEST = new RegExp(
  /\b\w*[aA]pi\s*\.\s*delete\b|['"`](?:delete|DELETE)['"`]|/.source + TO_MEMORIES.source,
  'g'
)

/** How many such places a file has; null when it has none and names no delete helper. */
const deletePlaces = (code: string): number | null => {
  const live = code.replace(/^\s*(\/\/|\*|\/\*).*$/gm, '')
  const requests = live.match(live.includes('/v3/memories') ? ANY_REQUEST : TO_MEMORIES) ?? []
  const places = (live.match(HELPER_CALL) ?? []).length + requests.length
  return places || HELPER.test(live) ? places : null
}

it.each([
  'omiApi.delete(`/v3/memories/${id}`)',
  'omiApi.delete<void>(`/v3/memories/${id}`)',
  "const path = '/v3/memories/' + id\nvoid omiApi.delete(path)",
  "net.fetch(`${base}/v3/memories/${id}`, { method: 'DELETE' })",
  "authed('/v3/memories/' + id, 'DELETE')",
  'omiApi\n  .delete(`/v3/memories/${id}`)',
  "void delete_memories_v3_memories_delete({ scope: 'all' }, headers)",
  'const { deleteMemory } = useMemories()',
  'omiApi.delete(`${MEMORIES_PATH}/${id}`)',
  'client.delete(`/v3/memories/${id}`)',
  'await deleteCloudConversation(id)'
])('notices %s', (code) => {
  expect(deletePlaces(code)).not.toBeNull()
})

it('ignores other deletes', () => {
  expect(deletePlaces('ids.delete(id); omiApi.delete(`/v1/goals/${id}`)')).toBeNull()
})

// Only the person may delete a memory. Every place that can is counted here, with the button
// behind it, so a background job that starts deleting memories fails this test, also inside
// a listed file. A job that calls a listed function under another name is not noticed.
it('only places where the person presses delete can delete memories', () => {
  const places = Object.entries(sources)
    .filter(([path]) => !path.endsWith('.generated.ts'))
    .map(([path, code]) => [path.replace(/^(\.\.\/)+|^\.\//, ''), deletePlaces(code)] as const)
    .filter(([, count]) => count !== null)
  expect(Object.fromEntries(places)).toEqual({
    'calendarConnect.ts': 1, // path in a constant, but it is the calendar connection
    'conversations/mutations.ts': 1, // the helper that deletes a conversation
    'hooks/useMemories.ts': 1, // delete on one memory
    'memoriesBulk.ts': 2, // the helper for the selected ones and its request
    'pages/ConversationDetail.tsx': 1, // delete on the open conversation
    'pages/Conversations.tsx': 1, // delete on the selected conversations
    'pages/Memories.tsx': 2 // delete one, delete the selected ones
  })
})
