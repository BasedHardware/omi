import { readFileSync } from 'node:fs';
import path from 'node:path';
import { describe, expect, it, vi } from 'vitest';

/**
 * The background half of notification routing.
 *
 * A recap notification clicked while the app is backgrounded is handled by the
 * service worker, not by `useNotifications`. `/recaps` was removed and not
 * redirected, so a worker still pointing there lands the click on a 404 even
 * though the in-app mapping is correct.
 */

const templatePath = path.join(
  import.meta.dirname,
  '..',
  '..',
  '..',
  'public',
  'firebase-messaging-sw.js.template',
);

type ClickHandler = (event: {
  notification: { data: Record<string, string>; close: () => void };
  waitUntil: (value: unknown) => void;
}) => void;

const ORIGIN = 'https://app.omi.me';

function notificationClickHandler(): { run: ClickHandler; openedUrls: string[] } {
  const listeners = new Map<string, ClickHandler>();
  const openedUrls: string[] = [];

  const self = {
    location: { origin: ORIGIN },
    registration: { showNotification: () => {} },
    skipWaiting: () => {},
    addEventListener: (type: string, handler: ClickHandler) =>
      listeners.set(type, handler),
  };
  const clients = {
    matchAll: async () => [],
    openWindow: async (url: string) => {
      openedUrls.push(url);
    },
    claim: async () => {},
  };
  const firebase = {
    initializeApp: () => {},
    messaging: () => ({ onBackgroundMessage: () => {} }),
  };

  const source = readFileSync(templatePath, 'utf8');
  new Function('self', 'clients', 'firebase', 'importScripts', 'console', source)(
    self,
    clients,
    firebase,
    () => {},
    { log: () => {} },
  );

  const handler = listeners.get('notificationclick');
  if (!handler) throw new Error('service worker registered no notificationclick');
  return { run: handler, openedUrls };
}

async function clickTarget(navigateTo: string): Promise<string> {
  const { run, openedUrls } = notificationClickHandler();
  const waited: unknown[] = [];
  run({
    notification: { data: { navigate_to: navigateTo }, close: () => {} },
    waitUntil: (value) => waited.push(value),
  });
  await Promise.all(waited);
  return openedUrls[0] ?? '';
}

describe('firebase messaging service worker log', () => {
  it('leaves out what a message says', () => {
    const listeners = new Map<string, (event: unknown) => void>();
    const shown: string[] = [];
    const log = vi.fn();
    let receive = (_payload: unknown) => {};
    const source = readFileSync(templatePath, 'utf8');
    new Function('self', 'clients', 'firebase', 'importScripts', 'console', source)(
      {
        location: { origin: ORIGIN },
        registration: { showNotification: (title: string) => shown.push(title) },
        addEventListener: (type: string, handler: (event: unknown) => void) =>
          listeners.set(type, handler),
      },
      { matchAll: async () => [], openWindow: async () => {} },
      {
        initializeApp: () => {},
        messaging: () => ({
          onBackgroundMessage: (handler: typeof receive) => (receive = handler),
        }),
      },
      () => {},
      { log },
    );
    receive({ notification: { title: 'private' }, data: {} });
    listeners.get('push')?.({ data: { json: () => 'private' } });
    listeners.get('notificationclick')?.({
      notification: { title: 'private', data: {}, close: () => {} },
      waitUntil: () => {},
    });
    expect(shown).toEqual(['private']);
    expect(log).not.toHaveBeenCalled();
  });
});

describe('firebase messaging service worker routing', () => {
  it('opens a backgrounded recap notification on the timeline', async () => {
    expect(await clickTarget('/daily-summary/recap-7')).toBe(
      `${ORIGIN}/conversations?recap=recap-7`,
    );
  });

  it('opens the legacy /recaps payload on the timeline too', async () => {
    expect(await clickTarget('/recaps/recap-7')).toBe(
      `${ORIGIN}/conversations?recap=recap-7`,
    );
  });
});

/** The worker plus the parts of the 10.7.1 SDK that listen ahead of or behind it. */
function workerWithSdk() {
  type Listener = (event: any) => void;
  const listeners: Array<[string, Listener]> = [];
  const showNotification = vi.fn();
  const sdkClick = vi.fn();
  const openedUrls: string[] = [];
  const addEventListener = (type: string, handler: Listener) =>
    listeners.push([type, handler]);
  let background: Listener = () => {};
  const firebase = {
    initializeApp: () => {},
    messaging: () => {
      addEventListener('push', (event) => {
        const payload = event.data.json();
        if (payload.notification) showNotification('', payload.notification);
        background(payload);
      });
      addEventListener('notificationclick', (event) => {
        if (!event.notification.data?.FCM_MSG) return;
        sdkClick();
        event.stopImmediatePropagation();
      });
      return { onBackgroundMessage: (handler: Listener) => (background = handler) };
    },
  };
  new Function(
    'self',
    'clients',
    'firebase',
    'importScripts',
    'console',
    readFileSync(templatePath, 'utf8'),
  )(
    {
      location: { origin: ORIGIN },
      registration: { showNotification },
      addEventListener,
    },
    {
      matchAll: async () => [],
      openWindow: async (url: string) => void openedUrls.push(url),
    },
    firebase,
    () => {},
    { log: () => {} },
  );

  const dispatch = (type: string, event: object) => {
    let stopped = false;
    const full = { ...event, stopImmediatePropagation: () => (stopped = true) };
    for (const [name, handler] of listeners) {
      if (name === type && !stopped) handler(full);
    }
  };
  return {
    showNotification,
    sdkClick,
    openedUrls,
    push: (payload: object) => dispatch('push', { data: { json: () => payload } }),
    click: async (data: object) => {
      const waited: unknown[] = [];
      dispatch('notificationclick', {
        notification: { data, close: () => {} },
        waitUntil: (value: unknown) => waited.push(value),
      });
      await Promise.all(waited);
    },
  };
}

describe('firebase messaging service worker with the SDK listening', () => {
  it('routes a click on a notification the SDK showed', async () => {
    const worker = workerWithSdk();
    await worker.click({ FCM_MSG: { data: { navigate_to: '/chat/omi' } } });
    expect(worker.openedUrls).toEqual([`${ORIGIN}/home?chatApp=omi`]);
  });

  it('leaves an SDK notification without a path to the SDK', async () => {
    const worker = workerWithSdk();
    await worker.click({ FCM_MSG: {} });
    expect(worker.sdkClick).toHaveBeenCalled();
    expect(worker.openedUrls).toEqual([]);
  });

  it.each([
    { type: 'action_item_delete', action_item_id: 'a' },
    { type: 'action_item_batch_delete', ids: 'a' },
    { type: 'action_item_update', action_item_id: 'a', description: 'Buy milk' },
  ])('shows nothing for a phone-only $type push', (data) => {
    const worker = workerWithSdk();
    worker.push({ notification: { icon: '/logo.png' }, data });
    expect(worker.showNotification).not.toHaveBeenCalled();
  });

  it('shows a data-only reminder with its description and keeps it up', () => {
    const worker = workerWithSdk();
    worker.push({
      data: { title: 'Task', description: 'Buy milk', type: 'action_item_reminder' },
    });
    expect(worker.showNotification).toHaveBeenCalledWith(
      'Task',
      expect.objectContaining({ body: 'Buy milk', requireInteraction: true }),
    );
  });
});
