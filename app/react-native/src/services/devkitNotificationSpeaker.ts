import AsyncStorage from '@react-native-async-storage/async-storage';

import { omiBle } from './omiBle';
import { tts } from './tts';

export type DevkitNotificationSource = 'calendar' | 'reminder' | 'omi' | 'other';

export interface DevkitNotification {
  id: string;
  title: string;
  body?: string;
  source?: DevkitNotificationSource;
  createdAt: number;
}

const QUEUE_KEY = 'devkit.notificationSpeaker.queue.v1';
const ENABLED_KEY = 'devkit.notificationSpeaker.enabled.v1';
const MAX_QUEUE = 50;
const MAX_AGE_MS = 24 * 60 * 60 * 1000;

let flushing: Promise<number> | null = null;

function nowMs(): number {
  return Date.now();
}

function normalizeNotification(n: DevkitNotification): DevkitNotification | null {
  const id = n.id?.trim();
  const title = n.title?.trim();
  if (!id || !title) return null;
  return {
    id,
    title,
    body: n.body?.trim() || undefined,
    source: n.source ?? 'other',
    createdAt: Number.isFinite(n.createdAt) ? n.createdAt : nowMs(),
  };
}

function prune(queue: DevkitNotification[], now: number = nowMs()): DevkitNotification[] {
  const fresh = queue.filter((n) => now - n.createdAt <= MAX_AGE_MS);
  if (fresh.length <= MAX_QUEUE) return fresh;
  return fresh.slice(fresh.length - MAX_QUEUE);
}

function notificationSpeechText(n: DevkitNotification): string {
  const body = n.body?.trim();
  return body ? `${n.title}. ${body}` : n.title;
}

async function readQueue(): Promise<DevkitNotification[]> {
  try {
    const raw = await AsyncStorage.getItem(QUEUE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return [];
    const normalized = parsed
      .map((x) => normalizeNotification(x as DevkitNotification))
      .filter((x): x is DevkitNotification => x !== null);
    return prune(normalized);
  } catch (e) {
    console.warn('[devkitNotificationSpeaker] read queue failed:', e);
    return [];
  }
}

async function writeQueue(queue: DevkitNotification[]): Promise<void> {
  await AsyncStorage.setItem(QUEUE_KEY, JSON.stringify(prune(queue)));
}

export async function isDevkitNotificationSpeechEnabled(): Promise<boolean> {
  try {
    return (await AsyncStorage.getItem(ENABLED_KEY)) === 'true';
  } catch {
    return false;
  }
}

export async function setDevkitNotificationSpeechEnabled(enabled: boolean): Promise<void> {
  await AsyncStorage.setItem(ENABLED_KEY, enabled ? 'true' : 'false');
}

export async function getPendingDevkitNotifications(): Promise<DevkitNotification[]> {
  return readQueue();
}

export async function clearPendingDevkitNotifications(): Promise<void> {
  await AsyncStorage.removeItem(QUEUE_KEY);
}

async function speakNotification(n: DevkitNotification): Promise<boolean> {
  try {
    return await tts.speakOnOmi(notificationSpeechText(n));
  } catch (e) {
    console.warn('[devkitNotificationSpeaker] speak failed:', e);
    return false;
  }
}

/**
 * Enqueue a notification. If DevKit is connected and speech is enabled, speak it
 * immediately; otherwise persist it for the next BLE reconnect/flush.
 */
export async function enqueueDevkitNotification(notification: DevkitNotification): Promise<'spoken' | 'queued' | 'ignored'> {
  const n = normalizeNotification(notification);
  if (!n) return 'ignored';

  const enabled = await isDevkitNotificationSpeechEnabled();
  if (!enabled) return 'ignored';

  const connected = await omiBle.isConnected().catch(() => false);
  if (connected) {
    const spoke = await speakNotification(n);
    if (spoke) return 'spoken';
  }

  const queue = await readQueue();
  if (!queue.some((q) => q.id === n.id)) {
    queue.push(n);
    await writeQueue(queue);
  }
  return 'queued';
}

/**
 * Flush queued notifications when DevKit is connected. Serialized so reconnect
 * events do not speak duplicates concurrently.
 */
export async function flushDevkitNotificationQueue(): Promise<number> {
  if (flushing) return flushing;
  flushing = (async () => {
    const enabled = await isDevkitNotificationSpeechEnabled();
    if (!enabled) return 0;
    const connected = await omiBle.isConnected().catch(() => false);
    if (!connected) return 0;

    const queue = await readQueue();
    if (queue.length === 0) return 0;

    let spoken = 0;
    const remaining: DevkitNotification[] = [];
    for (let i = 0; i < queue.length; i++) {
      const n = queue[i]!;
      const stillConnected = await omiBle.isConnected().catch(() => false);
      if (!stillConnected) {
        remaining.push(...queue.slice(i));
        break;
      }
      const ok = await speakNotification(n);
      if (ok) {
        spoken++;
      } else {
        // Keep failed notification for a later attempt; avoid tight loop.
        remaining.push(...queue.slice(i));
        break;
      }
    }
    await writeQueue(remaining);
    return spoken;
  })().finally(() => {
    flushing = null;
  });
  return flushing;
}

export const __test__ = {
  normalizeNotification,
  prune,
  notificationSpeechText,
  MAX_QUEUE,
  MAX_AGE_MS,
};
