import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

type Message = { notification: { title: string }; data: Record<string, string> };

const firebase = vi.hoisted(() => ({
  deleteFCMToken: vi.fn(async () => {}),
  getCurrentFCMToken: vi.fn(async () => 'token'),
  requestNotificationPermission: vi.fn(),
  getNotificationPermission: () => 'granted',
  onForegroundMessage: vi.fn(),
}));
vi.mock('@/lib/firebase', () => firebase);
vi.mock('@/lib/api', () => ({ registerFCMToken: vi.fn(async () => {}) }));
vi.mock('@tschk/moonshine-next/navigation', () => {
  const router = { push: vi.fn() };
  return { useRouter: () => router };
});

import { useNotifications } from '@/hooks/useNotifications';
import { setCacheOwner } from '@/lib/cache';
import { closePageNotifications } from '@/lib/pageNotifications';

let onScreen: string[];
let receive: (message: Message) => void;

class ShownNotification {
  static permission = 'granted';
  onclose: (() => void) | null = null;
  constructor(private title: string) {
    onScreen.push(title);
  }
  close() {
    onScreen = onScreen.filter((title) => title !== this.title);
    this.onclose?.();
  }
}

beforeEach(() => {
  onScreen = [];
  localStorage.clear();
  setCacheOwner('first');
  vi.stubGlobal('Notification', ShownNotification);
  Object.defineProperty(navigator, 'serviceWorker', { configurable: true, value: {} });
  firebase.onForegroundMessage.mockImplementation(async (handler) => {
    receive = handler;
    return () => {};
  });
});
afterEach(() => {
  Reflect.deleteProperty(navigator, 'serviceWorker');
  vi.unstubAllGlobals();
});

async function openApp() {
  const view = renderHook(() => useNotifications());
  await waitFor(() => expect(view.result.current.isLoading).toBe(false));
  return view;
}

it('closes what earlier screens of the page have shown', async () => {
  const { result, unmount } = await openApp();
  act(() => {
    receive({ notification: { title: 'message' }, data: { notification_id: '1' } });
    result.current.sendTestNotification();
  });
  unmount(); // every navigation remounts the hook
  expect(onScreen).toEqual(['message', 'Test Notification']);
  closePageNotifications();
  expect(onScreen).toEqual([]);
});

it('shows nothing that arrives after the sign-in ended', async () => {
  const { result } = await openApp();
  setCacheOwner('second'); // the screens of the first account are still mounted
  act(() => receive({ notification: { title: 'late' }, data: {} }));
  expect(onScreen).toEqual([]);
  expect(result.current.notifications).toEqual([]);
});
