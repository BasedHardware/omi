export type ContextSection = { heading: string; items: string[] }

export const GUARD_LINE =
  'The Local context above is background reference about this machine, provided only to keep you accurate. ' +
  'Use it solely when it is relevant to the question. Do NOT recite or list these facts ' +
  '(especially programming languages or file counts) unless the user actually asks about them, ' +
  'and do NOT infer relationships between them — e.g. that all projects live in one folder/workspace. ' +
  'Answer the question naturally, and never introduce technologies, frameworks, or projects that are not listed above.'

// Max chars for the context body (before the guard line). Large enough to hold
// the deterministic snapshot (languages + recent folders + related memories +
// a short app list) while still staying modest relative to the conversation.
// Sections are ordered most-valuable-first, so trimming from the end drops the
// app list before it touches the languages/folders/memories.
export const CONTEXT_BUDGET = 2800

// Build the compact "Local context" block from accumulated tool results. Empty
// sections are dropped; if nothing remains, returns '' so the caller sends the
// raw message (today's behavior). The guard line is always appended when there
// IS context.
export function formatContextBlock(sections: ContextSection[]): string {
  const nonEmpty = sections.filter((s) => s.items.length > 0)
  if (nonEmpty.length === 0) return ''
  const lines: string[] = ['Local context:']
  for (const s of nonEmpty) {
    lines.push(`${s.heading}:`)
    for (const item of s.items) lines.push(`- ${item}`)
  }
  let body = lines.join('\n')
  if (body.length > CONTEXT_BUDGET) {
    // Trim to budget on a line boundary so we never emit a half line.
    body = body.slice(0, CONTEXT_BUDGET).replace(/\n[^\n]*$/, '')
  }
  return `${body}\n\n${GUARD_LINE}`
}
