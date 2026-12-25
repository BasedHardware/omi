// "Screen Sharing in Chat" for the tools chat, agents and voice call.
//
// One rule for every tool that can return screen data: when the setting is off the
// tool answers that it is off. Checked at DISPATCH, so a change applies to the next
// call. Same "POLICY_DENIED: <json>" shape macOS emits (ChatToolExecutor's
// policyDeniedMessage), so the model can parse the refusal.
import { getAppSettings } from '../appSettings'
import { tablesAllowed, type QueryRunner } from '../assistants/core/readOnlySql'
import type { ProductToolExecutor } from './toolRelayBridge'

export const SCREEN_HISTORY_CAPABILITY = 'desktop.context.screen_history'

export function isScreenSharingEnabled(): boolean {
  return getAppSettings().chatScreenshotSharingEnabled
}

export function screenSharingDeniedMessage(
  tool: string,
  capability: string,
  what = 'Screen sharing'
): string {
  // Keys are emitted in sorted order to match Swift's JSONSerialization .sortedKeys.
  return `POLICY_DENIED: ${JSON.stringify({
    capability,
    code: 'disabled_by_user_setting',
    message: `${what} is turned off. The user can enable "Screen Sharing in Chat" in Settings → Privacy to let Omi see the screen.`,
    ok: false,
    tool
  })}`
}

/** Refuse the whole tool while the setting is off. */
export function requireScreenSharing(
  tool: string,
  executor: ProductToolExecutor,
  isSharingEnabled: () => boolean = isScreenSharingEnabled
): ProductToolExecutor {
  return async (input, ctx) =>
    isSharingEnabled()
      ? executor(input, ctx)
      : screenSharingDeniedMessage(tool, SCREEN_HISTORY_CAPABILITY)
}

/** Tables that ARE screen data: captured frames, and what was read off them. */
const SCREEN_TABLES: ReadonlySet<string> = new Set([
  'rewind_frames',
  'rewind_frames_fts',
  'insights',
  'focus_sessions'
])

/** Columns of the task and memory tables that describe the screen a row came from. */
const SCREEN_COLUMNS: ReadonlySet<string> = new Set([
  'source_app',
  'window_title',
  'context_summary',
  'current_activity',
  'metadata_json'
])

export function withoutScreenTables(allowlist: ReadonlySet<string>): ReadonlySet<string> {
  return new Set([...allowlist].filter((table) => !SCREEN_TABLES.has(table)))
}

/** True when a query names screen data: one of the screen tables, or a screen
 *  column of a table that stays readable. */
export function queryReadsScreenData(query: string, allowlist: ReadonlySet<string>): boolean {
  const words = query.toLowerCase().match(/[a-z_]+/g) ?? []
  return (
    words.some((word) => SCREEN_COLUMNS.has(word)) ||
    (tablesAllowed(query, allowlist) && !tablesAllowed(query, withoutScreenTables(allowlist)))
  )
}

/** `SELECT *` names no column, so drop the screen columns from its result. */
export function dropScreenColumns(runQuery: QueryRunner): QueryRunner {
  return (sql) => {
    const { columns, rows } = runQuery(sql)
    const keep = columns.flatMap((c, i) => (SCREEN_COLUMNS.has(c.toLowerCase()) ? [] : [i]))
    return { columns: keep.map((i) => columns[i]), rows: rows.map((r) => keep.map((i) => r[i])) }
  }
}
