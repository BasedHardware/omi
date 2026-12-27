// Outbox state of local recordings, driver-agnostic like conversationFolders.ts so the
// SQL is unit-testable under node:sqlite.
import type { ConversationSyncPatch } from '../../shared/types'
import { isBeingSent } from './uploadGate'

export interface ConversationOutboxDb {
  prepare(sql: string): { run: (...params: unknown[]) => unknown }
}

/** See updateLocalConversationSync in db.ts. */
export function updateConversationSyncOn(
  db: ConversationOutboxDb,
  id: string,
  patch: ConversationSyncPatch
): void {
  const sets = ['sync_state = ?']
  const params: unknown[] = [patch.syncState]
  if (patch.cloudId !== undefined) {
    sets.push('cloud_id = ?')
    params.push(patch.cloudId)
  }
  if (patch.syncError !== undefined) {
    sets.push('sync_error = ?')
    params.push(patch.syncError)
  }
  if (patch.attempts === 'add') sets.push('sync_attempts = sync_attempts + 1')
  if (patch.attempts === 'restart') sets.push('sync_attempts = 1')
  let where = 'id = ?'
  params.push(id)
  if (patch.onlyFrom) {
    where += ' AND sync_state = ?'
    params.push(patch.onlyFrom)
  }
  db.prepare(`UPDATE local_conversation SET ${sets.join(', ')} WHERE ${where}`).run(...params)
}

/** A row read as 'posting' that no window is sending was left by an app or window that
 * closed during the upload. The server may have it, so it becomes 'unconfirmed'. Done on
 * every read, so no reader takes it for an upload that is still running. */
export function recoverInterruptedPostOn<
  T extends { id: string; syncState: string | null; syncError: string | null }
>(db: ConversationOutboxDb, row: T): T {
  if (row.syncState !== 'posting' || isBeingSent(row.id)) return row
  const recovered = {
    syncState: 'unconfirmed' as const,
    syncError: 'recovered: app closed during a previous post'
  }
  updateConversationSyncOn(db, row.id, { ...recovered, onlyFrom: 'posting' })
  return { ...row, ...recovered }
}
