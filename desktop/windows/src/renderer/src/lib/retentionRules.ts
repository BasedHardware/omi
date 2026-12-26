// A conversation normalized for the sweep: its id, where it lives, its kind (local
// only), and the plain transcript text.
export type SweepConvo = {
  id: string
  source: 'local' | 'cloud'
  kind?: string
  text: string
}

// Count real words in a transcript, dropping the section/speaker scaffolding the
// recorder adds ("Microphone:", "System audio:", "You:", "Speaker 1:").
export function transcriptWordCount(transcript: string): number {
  const cleaned = (transcript ?? '')
    .replace(/^(microphone|system audio):/gim, ' ')
    .replace(/^[A-Za-z ]{1,20}:/gm, ' ') // leading "You:" / "Speaker 1:" labels
    .replace(/\s+/g, ' ')
    .trim()
  if (!cleaned) return 0
  return cleaned.split(' ').filter(Boolean).length
}

// A conversation is "empty" (not worth keeping) under 5 real words.
export function isEmptyConversation(transcript: string): boolean {
  return transcriptWordCount(transcript) < 5
}

// Ids of the local recordings that are near-empty. A missing cloud transcript is not
// evidence that a recording is empty, so cloud rows never qualify.
export function planRetention(convos: SweepConvo[]): string[] {
  return convos
    .filter((c) => c.source === 'local' && c.kind !== 'chat' && isEmptyConversation(c.text))
    .map((c) => c.id)
}
