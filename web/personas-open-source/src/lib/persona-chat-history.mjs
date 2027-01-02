export function shouldPersistHistory({ hydrated, messages }) {
  return hydrated === true && Array.isArray(messages) && messages.length > 0;
}

export function readHistory(data) {
  return Array.isArray(data?.messages) ? data.messages : [];
}

/**
 * Merge persisted messages with local messages without losing concurrent-tab turns.
 * Preserves existing order, updates matching IDs in place, and appends new messages.
 */
export function mergeHistoryMessages(existing, incoming) {
  const base = Array.isArray(existing) ? existing : [];
  const next = Array.isArray(incoming) ? incoming : [];
  const merged = [...base];
  const indexById = new Map();
  for (let i = 0; i < merged.length; i += 1) {
    const id = merged[i]?.id;
    if (id !== undefined && id !== null) indexById.set(String(id), i);
  }
  for (const msg of next) {
    const id = msg?.id;
    if (id !== undefined && id !== null) {
      const key = String(id);
      const existingIndex = indexById.get(key);
      if (existingIndex !== undefined) {
        merged[existingIndex] = msg;
      } else {
        indexById.set(key, merged.length);
        merged.push(msg);
      }
    } else {
      merged.push(msg);
    }
  }
  return merged;
}
