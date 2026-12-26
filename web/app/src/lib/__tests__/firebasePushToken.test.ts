import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const messaging = vi.hoisted(() => {
  for (const key of ['API_KEY', 'PROJECT_ID', 'APP_ID', 'AUTH_DOMAIN']) {
    process.env[`NEXT_PUBLIC_FIREBASE_${key}`] = 'test';
  }
  process.env.NEXT_PUBLIC_FIREBASE_MESSAGING_SENDER_ID = '1';
  process.env.NEXT_PUBLIC_FIREBASE_STORAGE_BUCKET = 'test';
  return { deleteToken: vi.fn() };
});
vi.mock('firebase/app', () => ({ initializeApp: () => ({}), getApps: () => [{}] }));
vi.mock('firebase/auth', () => ({
  getAuth: () => ({}),
  GoogleAuthProvider: class {
    setCustomParameters() {}
  },
  OAuthProvider: class {
    addScope() {}
  },
  onAuthStateChanged: vi.fn(),
}));
vi.mock('firebase/messaging', () => ({
  deleteToken: messaging.deleteToken,
  getMessaging: () => ({}),
  getToken: vi.fn(),
  onMessage: vi.fn(),
  isSupported: async () => true,
}));

import { deleteFCMToken } from '@/lib/firebase';

describe('deleteFCMToken', () => {
  const unsubscribe = vi.fn();
  const getSubscription = vi.fn();
  const close = vi.fn();
  let shown: { close: () => void }[];

  beforeEach(() => {
    vi.spyOn(console, 'warn').mockImplementation(() => {});
    unsubscribe.mockReset().mockResolvedValue(true);
    getSubscription.mockReset().mockResolvedValue(null);
    getSubscription.mockResolvedValueOnce({ unsubscribe });
    messaging.deleteToken.mockReset().mockResolvedValue(true);
    close.mockReset();
    shown = [{ close }];
    Object.defineProperty(navigator, 'serviceWorker', {
      configurable: true,
      value: {
        getRegistration: async () => ({
          pushManager: { getSubscription },
          getNotifications: async () => shown.splice(0),
        }),
      },
    });
  });
  afterEach(() => {
    Reflect.deleteProperty(navigator, 'serviceWorker');
    vi.restoreAllMocks();
  });

  it('ends the subscription and deletes the token', async () => {
    await deleteFCMToken();
    expect(unsubscribe).toHaveBeenCalledOnce();
    expect(messaging.deleteToken).toHaveBeenCalledOnce();
  });

  it('succeeds without the token delete once the subscription ended', async () => {
    messaging.deleteToken.mockRejectedValue(new Error('refused'));
    await expect(deleteFCMToken()).resolves.toBeUndefined();
    expect(unsubscribe).toHaveBeenCalledOnce();
  });

  it('fails while the subscription is still active', async () => {
    unsubscribe.mockResolvedValue(false);
    getSubscription.mockResolvedValue({ unsubscribe });
    await expect(deleteFCMToken()).rejects.toThrow('still active');
    expect(messaging.deleteToken).not.toHaveBeenCalled();
  });

  it('closes the shown notifications at once', async () => {
    unsubscribe.mockReturnValue(new Promise(() => {})); // no network
    void deleteFCMToken();
    await vi.waitFor(() => expect(unsubscribe).toHaveBeenCalled());
    expect(close).toHaveBeenCalledOnce();
  });

  it.each([
    ['ended', async () => true],
    ['could not be ended', () => Promise.reject(new Error('offline'))],
  ])('closes one shown before the subscription %s', async (_name, end) => {
    unsubscribe.mockImplementation(() => {
      shown.push({ close });
      return end();
    });
    await deleteFCMToken().catch(() => {});
    expect(close).toHaveBeenCalledTimes(2);
  });

  it('succeeds when another tab ended the subscription first', async () => {
    unsubscribe.mockResolvedValue(false);
    await expect(deleteFCMToken()).resolves.toBeUndefined();
  });

  it('deletes the token when there is no subscription', async () => {
    getSubscription.mockReset().mockResolvedValue(null);
    await deleteFCMToken();
    expect(messaging.deleteToken).toHaveBeenCalledOnce();
  });
});
