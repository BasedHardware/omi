// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { render, cleanup, fireEvent, screen } from '@testing-library/react'
import { ChatMessages } from './ChatMessages'
import type { ChatMsg } from '../../hooks/useChat'
import type { ChatEvidenceReferenceEnvelope } from '../../../../shared/knowledgeLedger'

// Render markdown as plain text — we only care about the copy affordance here,
// not how RevealMarkdown paints (that has its own test).
vi.mock('../Markdown', () => ({
  Markdown: ({ text }: { text: string }) => <span data-testid="md">{text}</span>
}))

const writeText = vi.fn().mockResolvedValue(undefined)

beforeEach(() => {
  writeText.mockClear()
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } })
})
afterEach(() => cleanup())

const assistant = (content: string): ChatMsg => ({ id: 'a1', role: 'assistant', content })
const user = (content: string): ChatMsg => ({ id: 'u1', role: 'user', content })

describe('ChatMessages copy button', () => {
  it('copies the assistant message text and flips to the copied state', async () => {
    render(<ChatMessages messages={[assistant('Hello from omi')]} sending={false} variant="main" />)

    const button = screen.getByRole('button', { name: 'Copy message' })
    fireEvent.click(button)

    expect(writeText).toHaveBeenCalledWith('Hello from omi')
    // The icon swaps to the check-tick, surfaced via the aria-label.
    await screen.findByRole('button', { name: 'Copied' })
  })

  it('offers copy on user messages too (the bar copies both roles)', () => {
    render(
      <ChatMessages messages={[user('what is my day like')]} sending={false} variant="overlay" />
    )

    fireEvent.click(screen.getByRole('button', { name: 'Copy message' }))
    expect(writeText).toHaveBeenCalledWith('what is my day like')
  })

  it('does not offer copy on the reply that is still streaming in', () => {
    // The last assistant message while `sending` is the in-flight reply — no copy
    // until it settles.
    render(<ChatMessages messages={[assistant('partial repl')]} sending={true} variant="main" />)
    expect(screen.queryByRole('button', { name: 'Copy message' })).toBeNull()
  })

  it('does not offer copy on an empty/whitespace message', () => {
    render(<ChatMessages messages={[assistant('   ')]} sending={false} variant="main" />)
    expect(screen.queryByRole('button', { name: 'Copy message' })).toBeNull()
  })

  // Regression: the button used to sit across a `mr-1`/`ml-1` margin gap from the
  // bubble. Because it reveals via `group-hover/msg` and rests at
  // `pointer-events-none`, the pointer crossing that empty gap dropped the group's
  // hover — the button flipped back to non-interactive and vanished before it could
  // be clicked. The hit region must stay contiguous: the button lives INSIDE the
  // `group/msg` bubble and abuts it flush (`right-full`/`left-full`, no margin).
  it.each(['user', 'assistant'] as const)(
    'keeps the %s copy button inside the hover group with no dead margin gap',
    (role) => {
      const msg: ChatMsg = { id: `${role}-1`, role, content: 'copy me' }
      const { container } = render(<ChatMessages messages={[msg]} sending={false} variant="main" />)
      const bubble = container.querySelector('[class*="group/msg"]') as HTMLElement
      const button = screen.getByRole('button', { name: 'Copy message' })
      // Contiguous hover: the button is a descendant of the hover-owning bubble.
      expect(bubble.contains(button)).toBe(true)
      // Flush against the bubble on the thread-facing side, no gap-opening margin.
      const flush = role === 'user' ? 'right-full' : 'left-full'
      expect(button.className).toContain(flush)
      expect(button.className).not.toMatch(/\b[mp][rl]-1\b/)
    }
  )
})

describe('ChatMessages — pending spinner (main + overlay)', () => {
  it.each(['overlay', 'main'] as const)(
    'shows the standalone spinning Omi mark (not a bubble) while the reply is pending [%s]',
    (variant) => {
      const { container } = render(
        <ChatMessages messages={[user('hi'), assistant('')]} sending={true} variant={variant} />
      )
      const spinner = screen.getByRole('status', { name: 'Omi is thinking' })
      expect(spinner.querySelector('svg.omi-thinking-spin')).not.toBeNull()
      // The loader is NOT itself a message bubble: only the user turn is a bubble,
      // the pending assistant turn is the standalone spinner.
      expect(container.querySelectorAll('[class*="group/msg"]').length).toBe(1)
    }
  )

  it.each(['overlay', 'main'] as const)(
    'swaps the spinner for a bubble once the reply has content [%s]',
    (variant) => {
      const { container } = render(
        <ChatMessages
          messages={[user('hi'), assistant('here is your answer')]}
          sending={true}
          variant={variant}
        />
      )
      expect(screen.queryByRole('status', { name: 'Omi is thinking' })).toBeNull()
      // Both turns are now bubbles (the assistant bubble carries bubble-in for the
      // pop-in); the loader is gone.
      expect(container.querySelectorAll('[class*="group/msg"]').length).toBe(2)
    }
  )
})

const image = {
  id: 'f-img',
  name: 'photo.png',
  mimeType: 'image/png',
  thumbnailUrl: 'https://cdn.omi/thumb.png'
}
const pdf = { id: 'f-pdf', name: 'report.pdf', mimeType: 'application/pdf' }

// The user bubble's inner text node carries `whitespace-pre-wrap`; a files-only
// message must NOT render it (no empty bubble).
const userBubbleText = (root: HTMLElement): HTMLElement | null =>
  root.querySelector('.whitespace-pre-wrap')

describe.each(['main', 'overlay'] as const)('ChatMessages [%s] — attachments', (variant) => {
  it('renders the attachment strip ABOVE the user bubble, with both cards and the text', () => {
    const messages: ChatMsg[] = [
      { id: 'm1', role: 'user', content: 'here you go', attachments: [image, pdf] }
    ]
    const { container } = render(
      <ChatMessages messages={messages} sending={false} variant={variant} />
    )
    const bubble = userBubbleText(container)
    expect(bubble?.textContent).toBe('here you go')
    const img = screen.getByAltText('photo.png')
    expect(img.getAttribute('src')).toBe('https://cdn.omi/thumb.png')
    expect(screen.getByText('application/pdf')).not.toBeNull()
    // Strip precedes the bubble in document order (rendered above it).
    expect(img.compareDocumentPosition(bubble as Node) & Node.DOCUMENT_POSITION_FOLLOWING).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING
    )
  })

  it('renders a files-only message as a strip with NO empty bubble', () => {
    const messages: ChatMsg[] = [{ id: 'm2', role: 'user', content: '', attachments: [pdf] }]
    const { container } = render(
      <ChatMessages messages={messages} sending={false} variant={variant} />
    )
    expect(screen.getByText('report.pdf')).not.toBeNull()
    expect(userBubbleText(container)).toBeNull()
  })

  it('leaves a message without attachments as a single bubble (no strip)', () => {
    const messages: ChatMsg[] = [{ id: 'm3', role: 'user', content: 'plain text' }]
    const { container } = render(
      <ChatMessages messages={messages} sending={false} variant={variant} />
    )
    expect(userBubbleText(container)?.textContent).toBe('plain text')
    expect(container.querySelector('img')).toBeNull()
    // The bubble div is the top-level message node (not wrapped in a strip column).
    expect((container.firstElementChild as HTMLElement).className).toContain('group/msg')
  })
})

// Shared-thread agent cards (B4, INV-CHAT-1): an assistant message carrying an
// agentSpawn / agentCompletion block renders as a card, not a text bubble.
const spawnCard = (provider?: string): ChatMsg => ({
  id: 'spawn-1',
  role: 'assistant',
  content: '',
  blocks: [
    {
      type: 'agentSpawn',
      id: 'spawn-1',
      pillId: 'pill-1',
      ...(provider ? { provider } : {}),
      sessionId: 'sess_1',
      runId: 'run_1',
      title: 'Build the report',
      objective: 'Assemble the weekly report and email it'
    }
  ]
})

const completionCard = (status: string, output: string): ChatMsg => ({
  id: 'done-1',
  role: 'assistant',
  content: '',
  blocks: [
    {
      type: 'agentCompletion',
      id: 'done-1',
      pillId: 'pill-1',
      sessionId: 'sess_1',
      runId: 'run_1',
      title: 'Build the report',
      promptSnippet: 'Assemble the weekly report',
      output,
      status
    }
  ]
})

describe('ChatMessages — shared-thread agent cards (B4)', () => {
  it('renders the spawn card with its title + objective (not a text bubble)', () => {
    render(<ChatMessages messages={[spawnCard()]} sending={false} variant="main" />)
    expect(screen.getByText('Build the report')).not.toBeNull()
    expect(screen.getByText('Assemble the weekly report and email it')).not.toBeNull()
    expect(screen.getByText('Running')).not.toBeNull()
    // A card is not a copyable text bubble.
    expect(screen.queryByRole('button', { name: 'Copy message' })).toBeNull()
  })

  // Quick win: the card used to show a generic Bot icon for every provider —
  // the block now carries the resolved adapter id, so a recognized provider
  // shows its real brand mark instead.
  it('shows the provider brand mark instead of the generic Bot icon when the block carries one', () => {
    const { container } = render(
      <ChatMessages messages={[spawnCard('hermes')]} sending={false} variant="main" />
    )
    // BrandImage (PNG-backed marks like hermes) renders an <img>; the Bot
    // fallback is an inline lucide <svg>, never an <img>.
    expect(container.querySelector('img')).not.toBeNull()
  })

  it('falls back to the generic Bot icon when the block carries no provider', () => {
    const { container } = render(
      <ChatMessages messages={[spawnCard()]} sending={false} variant="main" />
    )
    expect(container.querySelector('img')).toBeNull()
  })

  it('renders the completion card with a status label and its output', () => {
    render(
      <ChatMessages
        messages={[completionCard('succeeded', 'All done — sent.')]}
        sending={false}
        variant="main"
      />
    )
    expect(screen.getByText('Build the report')).not.toBeNull()
    expect(screen.getByText('Done')).not.toBeNull()
    expect(screen.getByText('All done — sent.')).not.toBeNull()
  })

  it('maps stopped + failed statuses to their labels', () => {
    const { rerender } = render(
      <ChatMessages messages={[completionCard('stopped', '')]} sending={false} variant="overlay" />
    )
    expect(screen.getByText('Stopped')).not.toBeNull()
    rerender(
      <ChatMessages
        messages={[completionCard('failed', 'it broke')]}
        sending={false}
        variant="overlay"
      />
    )
    expect(screen.getByText('Failed')).not.toBeNull()
  })

  it('keeps the reply pending while a task card trails it', () => {
    const { rerender } = render(
      <ChatMessages messages={[assistant(''), spawnCard()]} sending={true} variant="overlay" />
    )
    expect(screen.getByRole('status', { name: 'Omi is thinking' })).toBeTruthy()
    rerender(
      <ChatMessages messages={[assistant('partial'), spawnCard()]} sending={true} variant="main" />
    )
    expect(screen.queryByRole('button', { name: 'Copy message' })).toBeNull()
    rerender(
      <ChatMessages messages={[assistant('final'), spawnCard()]} sending={false} variant="main" />
    )
    expect(screen.getByRole('button', { name: 'Copy message' })).toBeTruthy()
  })

  it('a card as the last message while sending does NOT show the pending spinner', () => {
    // Regression: a spawn card can land as the last message mid-turn; the card
    // branch must precede the overlay pending-spinner branch (empty content +
    // last + sending), or the card would be swallowed by the thinking spinner.
    render(<ChatMessages messages={[user('go'), spawnCard()]} sending={true} variant="overlay" />)
    expect(screen.queryByRole('status', { name: 'Omi is thinking' })).toBeNull()
    expect(screen.getByText('Build the report')).not.toBeNull()
  })
})

const evidenceEnvelope = (): ChatEvidenceReferenceEnvelope => ({
  schemaVersion: 1,
  references: [
    {
      id: 'summary-1',
      kind: 'conversation_summary',
      state: 'available',
      title: 'Conversation summary',
      summary: 'A bounded conversation reference.',
      conversationId: 'conversation-1',
      metadata: {}
    },
    {
      id: 'loading-1',
      kind: 'conversation_segment',
      state: 'loading',
      title: 'Transcript segment',
      metadata: {}
    },
    {
      id: 'offline-1',
      kind: 'screen',
      state: 'offline',
      frameId: 'frame-offline',
      metadata: {}
    },
    {
      id: 'pruned-1',
      kind: 'keyframe',
      state: 'pruned',
      frameId: 'frame-pruned',
      metadata: {}
    },
    {
      id: 'failed-1',
      kind: 'request',
      state: 'failed',
      requestId: 'request-1',
      errorMessage: 'The requested frame could not be loaded.',
      metadata: {}
    },
    {
      id: 'future-1',
      kind: 'unknown',
      state: 'unknown',
      title: 'Future evidence',
      metadata: {}
    }
  ]
})

describe('ChatMessages — supplemental evidence', () => {
  it('renders answer text first and honestly shows every non-actionable state', () => {
    const answer = 'The answer remains available even when evidence is not.'
    render(
      <ChatMessages
        messages={[
          { id: 'answer-1', role: 'assistant', content: answer, evidence: evidenceEnvelope() }
        ]}
        sending={false}
        variant="main"
      />
    )

    const answerNode = screen.getByText(answer)
    const evidenceRegion = screen.getByRole('region', { name: 'Supporting evidence' })
    expect(
      answerNode.compareDocumentPosition(evidenceRegion) & Node.DOCUMENT_POSITION_FOLLOWING
    ).toBe(Node.DOCUMENT_POSITION_FOLLOWING)
    expect(screen.getByText('Available')).not.toBeNull()
    expect(screen.getByText('Loading')).not.toBeNull()
    expect(screen.getByText('Unavailable offline')).not.toBeNull()
    expect(screen.getByText('No longer available')).not.toBeNull()
    expect(screen.getByText('Failed to load')).not.toBeNull()
    expect(screen.getByText('Unavailable', { exact: true })).not.toBeNull()
    expect(screen.getByText('The requested frame could not be loaded.')).not.toBeNull()
    expect(
      screen.getByText('This evidence is from an unsupported version and cannot be opened here.')
    ).not.toBeNull()
    expect(evidenceRegion.querySelectorAll('a,button')).toHaveLength(0)
  })

  it('keeps the answer when the optional envelope has no references', () => {
    render(
      <ChatMessages
        messages={[
          {
            id: 'answer-2',
            role: 'assistant',
            content: 'Plain answer',
            evidence: { schemaVersion: 1, references: [] }
          }
        ]}
        sending={false}
        variant="overlay"
      />
    )
    expect(screen.getByText('Plain answer')).not.toBeNull()
    expect(screen.queryByRole('region', { name: 'Supporting evidence' })).toBeNull()
  })
})
