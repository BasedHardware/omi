import type { Memory } from '@/types/conversation';

/** Owner-only rows are for the open list: anything saved or shared drops them here. */
export function withoutOwnerOnly(memories: Memory[]): Memory[] {
  return memories.filter((memory) => !memory.owner_only);
}
