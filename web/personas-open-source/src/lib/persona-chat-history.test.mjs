import assert from 'node:assert/strict';
import test from 'node:test';

import { readHistory, shouldPersistHistory } from './persona-chat-history.mjs';

const message = { id: 1, text: 'hi', sender: 'user' };

test('history is written only after hydration and never empty', () => {
  assert.equal(shouldPersistHistory({ hydrated: false, messages: [message] }), false);
  assert.equal(shouldPersistHistory({ hydrated: true, messages: [] }), false);
  assert.equal(shouldPersistHistory({ hydrated: true, messages: [message] }), true);
});

test('history is read from one snapshot', () => {
  const messages = [message, { ...message, id: 2 }];
  assert.deepEqual(readHistory({ messages }), messages);
  assert.deepEqual(readHistory(undefined), []);
});
