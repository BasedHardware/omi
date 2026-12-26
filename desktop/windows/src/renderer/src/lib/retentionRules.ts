// A conversation normalized for the sweep: its id, where it lives, its kind (local
// only), and the plain transcript text.
export type SweepConvo = {
  id: string
  source: 'local' | 'cloud'
  kind?: string
  text: string
}

// One letter of a script written without spaces between words, plus Hangul.
const UNSPACED_LETTER =
  /(?=\p{L})[\p{scx=Han}\p{scx=Hiragana}\p{scx=Katakana}\p{scx=Hangul}\p{scx=Thai}]/u

// The server's text_word_count: each such letter counts, and so does each spaced word.
function wordsInToken(token: string): number {
  const parts = token.normalize('NFC').split(UNSPACED_LETTER)
  if (parts.length === 1) return 1
  return parts.length - 1 + parts.filter((part) => /[\p{L}\p{N}]/u.test(part)).length
}

// Drop the section/speaker scaffolding the recorder adds ("Microphone:",
// "System audio:", "You:", "Speaker 1:") and split on whitespace.
function transcriptTokens(transcript: string): string[] {
  const cleaned = (transcript ?? '')
    .replace(/^(microphone|system audio):/gim, ' ')
    .replace(/^[A-Za-z ]{1,20}:/gm, ' ') // leading "You:" / "Speaker 1:" labels
    .replace(/\s+/g, ' ')
    .trim()
  return cleaned ? cleaned.split(' ') : []
}

// Count whitespace-separated words in a transcript. The live split uses this one.
export function transcriptWordCount(transcript: string): number {
  return transcriptTokens(transcript).length
}

// Count speech in any language: decides only whether a recording is kept, so a
// sentence written without spaces must not look empty.
export function spokenWordCount(transcript: string): number {
  return transcriptTokens(transcript).reduce((total, token) => total + wordsInToken(token), 0)
}

// A conversation is "empty" (not worth keeping) under 5 real words.
export function isEmptyConversation(transcript: string): boolean {
  return spokenWordCount(transcript) < 5
}

// Ids of the local recordings that are near-empty. A missing cloud transcript is not
// evidence that a recording is empty, so cloud rows never qualify.
export function planRetention(convos: SweepConvo[]): string[] {
  return convos
    .filter((c) => c.source === 'local' && c.kind !== 'chat' && isEmptyConversation(c.text))
    .map((c) => c.id)
}
