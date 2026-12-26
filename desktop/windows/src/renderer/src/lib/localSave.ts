import { auth } from './firebase'
import type { LocalConversation } from '../../../shared/types'

export type LocalSave = {
  /** Resolves to false when the local data it belonged to was cleared since: nothing is stored
   *  then. Rejects when the local data is not known to be of the account it started with. */
  save: (c: LocalConversation) => Promise<boolean>
  /** Whether that account is still signed in. Ask before anything goes out after a save. */
  signedIn: () => boolean
}

/**
 * Notes the local data and the account that a recording or a chat belongs to. Call it when that
 * starts, not when it is saved: what is saved later goes there or nowhere.
 */
export function captureLocalSave(): LocalSave {
  const owner = auth.currentUser?.uid
  const localDataId = window.omi.localDataId().catch(() => undefined)
  return {
    save: async (c) => {
      const startedIn = await localDataId
      if (startedIn === undefined || !owner) throw new Error('its account is not known')
      return window.omi.insertLocalConversation(c, startedIn, owner)
    },
    signedIn: () => !!owner && auth.currentUser?.uid === owner
  }
}
