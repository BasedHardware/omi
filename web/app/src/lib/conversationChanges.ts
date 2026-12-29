import type { Conversation, Structured } from '@/types/conversation';

/** The fields of a conversation that changed. What is left out keeps its value. */
export type ConversationChanges = Partial<Omit<Conversation, 'structured'>> & {
  structured?: Partial<Structured>;
};

const TILE_FIELDS = ['status', 'home_step', 'discarded', 'starred', 'apps_results'];
const TILE_NOTE_FIELDS = [
  'title',
  'emoji',
  'category',
  'overview',
  'sections',
  'action_items',
];

function pick(source: object, fields: string[]) {
  return Object.fromEntries(
    Object.entries(source).filter(([field]) => fields.includes(field)),
  );
}

/** The part of a change that a tile shows. Lists never take over more than this. */
export function tileChanges(changes: ConversationChanges): ConversationChanges {
  return {
    ...pick(changes, TILE_FIELDS),
    ...(changes.structured && { structured: pick(changes.structured, TILE_NOTE_FIELDS) }),
  };
}

/** What a finished reprocess says. It never sets the star, so its copy may be old. */
export function reprocessChanges(result: Conversation): ConversationChanges {
  const { starred: _starred, ...changes } = result;
  return changes;
}

export function mergeChanges(
  conversation: Conversation,
  changes: ConversationChanges,
): Conversation {
  const { structured, ...fields } = changes;
  const merged = { ...conversation, ...fields };
  if (structured) merged.structured = { ...conversation.structured, ...structured };
  // Only the list says `home_step`. A new status ends the failed attempt it reported.
  if ('status' in changes && !('home_step' in changes) && merged.home_step === 'failed')
    merged.home_step = undefined;
  return merged;
}

/**
 * Changes made on this page, in order. An answer may be older than a change made while
 * it was on its way: note `size` when a request starts, and `apply` what came after.
 */
export class ConversationChangeLog {
  private entries: { id: string; changes: ConversationChanges }[] = [];

  get size(): number {
    return this.entries.length;
  }

  record(id: string, changes: ConversationChanges): void {
    this.entries.push({ id, changes });
  }

  apply(conversation: Conversation, since: number): Conversation {
    return this.entries
      .slice(since)
      .filter(({ id }) => id === conversation.id)
      .reduce((current, { changes }) => mergeChanges(current, changes), conversation);
  }
}
