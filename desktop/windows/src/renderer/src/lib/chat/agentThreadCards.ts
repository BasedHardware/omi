// Renderer projection of shared-thread agent cards (B4, INV-CHAT-1).
//
// The two cards (agentSpawn at launch, one agentCompletion at terminal) are
// written authoritatively into the kernel conversation by main; the renderer
// reads them via `getAgentCardsForChat` on load and receives live `agentCardEvent`
// writes. Each card becomes an assistant ChatMsg carrying its block. These are
// NOT persisted back into the local-conversation store — they are re-projected
// from the kernel store on every load, so the kernel stays the single authority
// and the local store never drifts.

import type { AgentThreadCardMsg } from '../../../../shared/types'
import type { ChatMsg } from '../../hooks/useChat'

/** Wrap a card as an assistant ChatMsg. The block's id is the msg id, so a card
 *  seen both on load and via the live event de-dupes to one bubble. */
export function agentCardToChatMsg(card: AgentThreadCardMsg): ChatMsg {
  return {
    id: card.block.id,
    role: 'assistant',
    content: '',
    blocks: [card.block],
    agentCardCreatedAtMs: card.createdAtMs
  }
}

// The kernel clock has millisecond precision. A quick run can start and finish
// in the same tick, so order launches before completions on a tie.
function compareCards(a: ChatMsg, b: ChatMsg): number {
  const time = (a.agentCardCreatedAtMs ?? 0) - (b.agentCardCreatedAtMs ?? 0)
  if (time) return time
  return (
    Number(a.blocks?.[0]?.type === 'agentCompletion') -
    Number(b.blocks?.[0]?.type === 'agentCompletion')
  )
}

/** A live completion can arrive before the stored launch card. Merge older
 *  cards before the next newer card, leaving text and live turns in place. */
export function mergeAgentCards(history: ChatMsg[], cards: AgentThreadCardMsg[]): ChatMsg[] {
  const present = new Set(history.map((m) => m.id))
  const additions: ChatMsg[] = []
  for (const card of cards) {
    if (present.has(card.block.id)) continue
    present.add(card.block.id)
    additions.push(agentCardToChatMsg(card))
  }
  if (!additions.length) return history
  additions.sort(compareCards)

  const merged: ChatMsg[] = []
  let i = 0
  for (const row of history) {
    if (row.agentCardCreatedAtMs !== undefined) {
      while (i < additions.length && compareCards(additions[i], row) < 0) {
        merged.push(additions[i++])
      }
    }
    merged.push(row)
  }
  return merged.concat(additions.slice(i))
}
