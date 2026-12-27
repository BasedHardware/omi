import { deleteFCMToken } from './firebase';

/**
 * The browser push token belongs to one account. Its owner is stored next to it,
 * and a token of any other account is deleted before a new one is requested.
 */
const STORAGE_KEY = 'omi-fcm-token';

interface StoredPushToken {
  owner: string;
  token: string | null; // null until the server has it
}

let releasing: Promise<void> = Promise.resolve();

function readStored(): Partial<StoredPushToken> | null {
  const raw = localStorage.getItem(STORAGE_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw) as Partial<StoredPushToken>;
  } catch {
    return {}; // a bare token from an older version names no owner
  }
}

/** The token already registered for this account, if any. */
export function registeredPushToken(owner: string): string | null {
  const stored = readStored();
  return stored?.owner === owner ? stored.token ?? null : null;
}

/** Record the owner before registering, and the token once the server has it. */
export function storePushToken(owner: string, token: string | null): void {
  const stored: StoredPushToken = { owner, token };
  localStorage.setItem(STORAGE_KEY, JSON.stringify(stored));
}

/**
 * Delete the stored push token unless `keepOwner` owns it. Rejects when the token
 * could not be deleted; it stays recorded, so the next call tries again.
 */
export function releaseOtherPushToken(keepOwner: string | null): Promise<void> {
  releasing = releasing
    .catch(() => {})
    .then(async () => {
      const raw = localStorage.getItem(STORAGE_KEY);
      const stored = readStored();
      if (!stored || (keepOwner && stored.owner === keepOwner)) return;
      await deleteFCMToken();
      // Another tab may have stored the next account's token meanwhile
      if (localStorage.getItem(STORAGE_KEY) === raw) localStorage.removeItem(STORAGE_KEY);
    });
  return releasing;
}
