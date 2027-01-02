import { ipcMain, type WebContents } from 'electron'
import { restoreKeptRecordings } from '../ipc/db'
import { withKgGraphCleared } from '../ipc/kg'
import {
  clearAccountData,
  isAccountChange,
  restoreAccountData,
  type AccountChange
} from './accountData'
import { finishErase } from './eraseHistory'
import { reason } from './heldFile'
import { getRewindAccount, getRewindAccountEpoch, setRewindAccount } from './rewindAccount'

const RETRY_MS = 60_000

/** Start working for `uid`, once nothing it had erased can come back. */
async function openAccount(uid: string): Promise<void> {
  const epoch = getRewindAccountEpoch()
  const superseded = (): boolean => epoch !== getRewindAccountEpoch()
  try {
    await finishErase(uid)
  } catch (e) {
    console.warn('[rewind] an earlier erase is not finished:', reason(e))
    setTimeout(() => superseded() || void openAccount(uid), RETRY_MS)
    return
  }
  if (superseded()) return
  setRewindAccount(uid)
  void restore(uid)
}

async function restore(uid: string): Promise<void> {
  const epoch = getRewindAccountEpoch()
  try {
    await restoreAccountData(uid)
  } catch (e) {
    console.warn('[rewind] could not restore history:', reason(e))
    setTimeout(() => epoch === getRewindAccountEpoch() && void restore(uid), RETRY_MS)
  }
}

/** `mainContents` is the main window, the only one that may change the account. */
export function registerRewindAccountHandlers(mainContents: () => WebContents | undefined): void {
  // Sign-out teardown: clear every user-scoped table so a second account on this
  // machine can't see the prior user's local data (renderer authTeardown.ts).
  // Capture and graph writes stop first so neither can add rows after the wipe.
  ipcMain.handle('db:wipeUserData', async (e, uid: string | null, change: AccountChange) => {
    if (e.sender !== mainContents() || !isAccountChange(uid, change)) {
      throw new Error('account change refused')
    }
    const leaving = uid ?? getRewindAccount()
    setRewindAccount(null)
    await withKgGraphCleared(() => clearAccountData(leaving, change)).catch((err) => {
      throw new Error(reason(err)) // the message of a file error names a path
    })
  })
  // The signed-in account, sent by the main window once its local data is ready.
  ipcMain.handle('rewind:setAccount', async (e, uid: string | null) => {
    if (!uid) return setRewindAccount(null)
    if (e.sender !== mainContents() || uid === getRewindAccount()) return
    // Before the app opens, so sign-out counts them. They stay kept when this fails.
    try {
      restoreKeptRecordings(uid)
    } catch (err) {
      console.warn('[account] could not bring back unsent recordings:', reason(err))
    }
    await openAccount(uid)
  })
}
