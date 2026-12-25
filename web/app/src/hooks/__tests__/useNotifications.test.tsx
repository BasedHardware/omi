import { act, renderHook, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  permission: 'default',
  registerFCMToken: vi.fn(),
}));
vi.mock('@tschk/moonshine-next/navigation', () => {
  const router = { push: vi.fn() };
  return { useRouter: () => router };
});
vi.mock('@/lib/firebase', () => ({
  requestNotificationPermission: vi.fn(async () => 'fixture-token'),
  getCurrentFCMToken: vi.fn(async () => 'fixture-token'),
  onForegroundMessage: vi.fn(async () => null),
  getNotificationPermission: () => mocks.permission,
}));
vi.mock('@/lib/api', () => ({
  registerFCMToken: mocks.registerFCMToken,
  unregisterFCMToken: vi.fn(),
}));

import { useNotifications } from '@/hooks/useNotifications';

beforeEach(() => {
  const store = new Map<string, string>();
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => void store.set(key, value),
    removeItem: (key: string) => void store.delete(key),
  });
  vi.stubGlobal('Notification', { permission: 'default' });
  Object.defineProperty(navigator, 'serviceWorker', { configurable: true, value: {} });
  vi.spyOn(console, 'error').mockImplementation(() => {});
});

it('registers this browser on the next visit when the first registration failed', async () => {
  mocks.registerFCMToken.mockRejectedValueOnce(new Error('offline'));
  const first = renderHook(() => useNotifications());
  await waitFor(() => expect(first.result.current.isLoading).toBe(false));
  await act(async () => {
    await first.result.current.requestPermission();
  });
  expect(mocks.registerFCMToken).toHaveBeenCalledTimes(1);
  first.unmount();

  mocks.permission = 'granted';
  mocks.registerFCMToken.mockResolvedValue(undefined);
  const second = renderHook(() => useNotifications());
  await waitFor(() => expect(second.result.current.isLoading).toBe(false));
  expect(mocks.registerFCMToken).toHaveBeenCalledTimes(2);
});
