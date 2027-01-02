import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { firebase, registerFCMToken } = vi.hoisted(() => ({
  firebase: {
    deleteFCMToken: vi.fn(),
    getCurrentFCMToken: vi.fn(),
    requestNotificationPermission: vi.fn(),
    onForegroundMessage: vi.fn(),
    getNotificationPermission: vi.fn(),
  },
  registerFCMToken: vi.fn(),
}));
vi.mock('@/lib/firebase', () => firebase);
vi.mock('@/lib/api', () => ({ registerFCMToken }));
vi.mock('@tschk/moonshine-next/navigation', () => {
  const router = { push: vi.fn() };
  return { useRouter: () => router };
});

import { useNotifications } from '@/hooks/useNotifications';
import { setCacheOwner } from '@/lib/cache';
import { registeredPushToken, storePushToken } from '@/lib/pushToken';

async function openApp() {
  const view = renderHook(() => useNotifications());
  await waitFor(() => expect(view.result.current.isLoading).toBe(false));
  return view;
}

describe('push token registration', () => {
  beforeEach(() => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    vi.stubGlobal('Notification', { permission: 'granted' });
    Object.defineProperty(navigator, 'serviceWorker', { configurable: true, value: {} });
    localStorage.clear();
    setCacheOwner('first');
    firebase.deleteFCMToken.mockReset().mockResolvedValue(undefined);
    firebase.getCurrentFCMToken.mockReset().mockResolvedValue('token');
    firebase.requestNotificationPermission.mockReset().mockResolvedValue('token');
    firebase.onForegroundMessage.mockReset().mockImplementation(async () => vi.fn());
    firebase.getNotificationPermission.mockReset().mockReturnValue('granted');
    registerFCMToken.mockReset().mockResolvedValue(undefined);
  });
  afterEach(() => {
    Reflect.deleteProperty(navigator, 'serviceWorker');
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('registers a token once', async () => {
    (await openApp()).unmount();
    expect(registeredPushToken('first')).toBe('token');
    await openApp();
    expect(registerFCMToken).toHaveBeenCalledOnce();
    expect(firebase.deleteFCMToken).not.toHaveBeenCalled();
  });

  it('registers the same token again a day later', async () => {
    (await openApp()).unmount();
    const now = Date.now();
    vi.spyOn(Date, 'now').mockReturnValue(now + 25 * 60 * 60 * 1000);
    (await openApp()).unmount();
    await openApp();
    expect(registerFCMToken.mock.calls).toEqual([['token'], ['token']]);
    expect(firebase.deleteFCMToken).not.toHaveBeenCalled();
  });

  it.each([
    ['the account is not known yet', null, 'granted'],
    ['notifications are not allowed yet', 'first', 'default'],
    ['notifications are blocked', 'first', 'denied'],
  ])(
    'sends nothing and asks nothing at a start when %s',
    async (_case, owner, permission) => {
      setCacheOwner(owner);
      vi.stubGlobal('Notification', { permission });
      firebase.getNotificationPermission.mockReturnValue(permission);
      await openApp();
      expect(registerFCMToken).not.toHaveBeenCalled();
      expect(firebase.requestNotificationPermission).not.toHaveBeenCalled();
    },
  );

  it('replaces a token stored without an owner once', async () => {
    localStorage.setItem('omi-fcm-token', 'bare:token');
    (await openApp()).unmount();
    await openApp();
    expect(firebase.deleteFCMToken).toHaveBeenCalledOnce();
    expect(registerFCMToken).toHaveBeenCalledOnce();
    expect(registeredPushToken('first')).toBe('token');
  });

  it('retries a registration that failed', async () => {
    registerFCMToken.mockRejectedValueOnce(new Error('offline'));
    (await openApp()).unmount();
    expect(registeredPushToken('first')).toBeNull();
    await openApp();
    expect(registerFCMToken).toHaveBeenCalledTimes(2);
    expect(registeredPushToken('first')).toBe('token');
  });

  it('asks for no token until the previous one is released', async () => {
    storePushToken('previous', 'old');
    firebase.deleteFCMToken.mockRejectedValueOnce(new Error('still active'));
    const { result } = await openApp();
    expect(firebase.getCurrentFCMToken).not.toHaveBeenCalled();
    expect(registerFCMToken).not.toHaveBeenCalled();
    await act(async () => {
      expect(await result.current.requestPermission()).toBe(true);
    });
    expect(registeredPushToken('first')).toBe('token');
  });

  it('keeps one message handler', async () => {
    const order: string[] = [];
    firebase.onForegroundMessage.mockImplementation(async () => {
      order.push('subscribe');
      return () => order.push('unsubscribe');
    });
    const { result, unmount } = await openApp();
    await act(async () => {
      await result.current.requestPermission();
    });
    unmount();
    expect(order).toEqual(['subscribe', 'unsubscribe', 'subscribe', 'unsubscribe']);
  });
});
