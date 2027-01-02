export function shouldPersistHistory({ hydrated, messages }) {
  return hydrated === true && Array.isArray(messages) && messages.length > 0;
}

export function readHistory(data) {
  return Array.isArray(data?.messages) ? data.messages : [];
}
