import type { OmiNotification } from '@/types/notification';
import { getCacheOwner } from './cache';

const STORAGE_KEY = 'omi-notification-history';
const PREVIOUS_KEY = 'omi-notifications'; // retired key
const MAX_NOTIFICATIONS = 100;

interface StoredNotifications {
  owner: string;
  notifications: OmiNotification[];
}

function readStored(): Partial<StoredNotifications> | null {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    return raw ? (JSON.parse(raw) as Partial<StoredNotifications>) : null;
  } catch {
    return null;
  }
}

/** The signed-in account's notification history in this browser. */
export function loadNotifications(): OmiNotification[] {
  const owner = getCacheOwner();
  if (typeof window === 'undefined' || !owner) return [];
  const stored = readStored();
  return stored?.owner === owner && Array.isArray(stored.notifications)
    ? stored.notifications
    : [];
}

export function saveNotifications(notifications: OmiNotification[]): void {
  const owner = getCacheOwner();
  if (typeof window === 'undefined' || !owner) return;
  try {
    const stored: StoredNotifications = {
      owner,
      notifications: notifications.slice(0, MAX_NOTIFICATIONS),
    };
    localStorage.setItem(STORAGE_KEY, JSON.stringify(stored));
  } catch (error) {
    console.error('Failed to save notifications:', error);
  }
}

/**
 * Drop stored history that is not `keepOwner`'s. Another tab may already have
 * signed in and saved its own, which stays.
 */
export function dropOtherNotifications(keepOwner: string | null): void {
  if (typeof window === 'undefined') return;
  try {
    localStorage.removeItem(PREVIOUS_KEY);
    if (localStorage.getItem(STORAGE_KEY) === null) return;
    if (!keepOwner || readStored()?.owner !== keepOwner)
      localStorage.removeItem(STORAGE_KEY);
  } catch {
    // Unavailable storage holds nothing to drop
  }
}
