import assert from 'node:assert/strict';
import test from 'node:test';

import {
  mergeHistoryMessages,
  readHistory,
  shouldPersistHistory,
} from './persona-chat-history.mjs';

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

test('mergeHistoryMessages retains concurrent-tab turns without duplicating shared IDs', () => {
  const shared = { id: 'm1', text: 'hello', sender: 'user' };
  const fromTabA = { id: 'm2', text: 'from A', sender: 'user' };
  const fromTabB = { id: 'm3', text: 'from B', sender: 'user' };
  const updatedShared = { id: 'm1', text: 'hello edited', sender: 'user' };

  assert.deepEqual(mergeHistoryMessages([shared, fromTabA], [updatedShared, fromTabB]), [
    updatedShared,
    fromTabA,
    fromTabB,
  ]);
  assert.deepEqual(mergeHistoryMessages([], [shared]), [shared]);
});
