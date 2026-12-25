// The word search behind the `semantic_search` tool, as pure SQL so the test can run
// it on a real SQLite (db.ts cannot load outside Electron).
//
// Date and app are filtered BEFORE the limit, so older or other-app matches can never
// crowd out the frames that were asked for. No word is required: a frame ranks by how
// many of the words it holds, then by bm25, then newest first.
import { expandRewindSearchWord, tokenizeRewindSearchQuery } from '../rewind/rewindSearchQuery'
import { REWIND_COLUMNS_QUALIFIED } from './rewindEmbeddingSql'

export interface ScreenWordSearchOptions {
  /** Oldest frame to return, epoch ms. */
  since: number
  /** Part of the app name, any case. */
  app?: string
  limit: number
}

/** Words that say nothing about what was on screen. Used only when the query has
 *  nothing else, otherwise a frame full of them would outrank the real match. */
const FILLER_WORDS: ReadonlySet<string> = new Set(
  (
    'a about an and are at by did do does for from had has have how i in into is it me my of on ' +
    'or read saw see seen that the their this to was we were what when where which who with you'
  ).split(' ')
)

/** Every word is one more pass over the index, on the main thread. */
const MAX_WORDS = 8

export function screenWordSearch(
  query: string,
  { since, app, limit }: ScreenWordSearchOptions
): { sql: string; params: (string | number)[] } | null {
  const words = tokenizeRewindSearchQuery(query)
  const telling = words.filter((w) => !FILLER_WORDS.has(w.toLowerCase()))
  const matches = (telling.length > 0 ? telling : words)
    .slice(0, MAX_WORDS)
    .map(expandRewindSearchWord)
    .filter((m): m is string => m !== null)
  if (matches.length === 0) return null

  const oneWord = `SELECT rowid AS id, bm25(rewind_frames_fts) AS score FROM rewind_frames_fts
     WHERE rewind_frames_fts MATCH ? AND rowid >= (SELECT MIN(id) FROM rewind_frames WHERE ts >= ?)`
  // SQLite's lower() folds ASCII only, so for other alphabets also try the name as
  // typed and with a capital first letter.
  const lower = app?.toLowerCase() ?? ''
  const appNames = app
    ? [...new Set([lower, app, lower.charAt(0).toUpperCase() + lower.slice(1)])]
    : []
  const appFilter = appNames.length
    ? `AND (instr(lower(rewind_frames.app), ?) > 0${' OR instr(rewind_frames.app, ?) > 0'.repeat(appNames.length - 1)})`
    : ''
  return {
    // MATERIALIZED: bm25() only works right on the FTS table, not merged into a GROUP BY.
    sql: `WITH word_hit AS MATERIALIZED (${matches.map(() => oneWord).join(' UNION ALL ')})
     SELECT ${REWIND_COLUMNS_QUALIFIED}
       FROM (SELECT id, COUNT(*) AS words, SUM(score) AS score FROM word_hit GROUP BY id) AS hit
       JOIN rewind_frames ON rewind_frames.id = hit.id
      WHERE rewind_frames.ts >= ? ${appFilter}
      ORDER BY hit.words DESC, hit.score ASC, rewind_frames.ts DESC
      LIMIT ?`,
    params: [...matches.flatMap((m) => [m, since]), since, ...appNames, limit]
  }
}
