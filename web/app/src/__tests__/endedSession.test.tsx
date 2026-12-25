import { act, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, expect, it, vi } from 'vitest';
import { useSyncExternalStore } from 'react';

/**
 * Firebase as it behaves: a refresh that is refused because the session is over signs the
 * person out, and the auth provider then has no user.
 */
const session = vi.hoisted(() => ({
  user: null as { uid: string; getIdToken: (force?: boolean) => Promise<string> } | null,
  refresh: async (): Promise<string> => 'new token',
  changed: () => {},
  push: vi.fn(),
}));
vi.mock('@/lib/firebase', () => ({
  getIdToken: async () => 'token',
  auth: {
    get currentUser() {
      return session.user;
    },
  },
}));
vi.mock('@/lib/clientDevice', () => ({ getWebDeviceIdHash: async () => null }));
vi.mock('@/components/auth/AuthProvider', () => ({
  useAuth: () => ({
    loading: false,
    user: useSyncExternalStore(
      (changed) => {
        session.changed = changed;
        return () => {};
      },
      () => session.user,
    ),
  }),
}));
vi.mock('@/components/ui/Toast', () => ({ useToast: () => ({ showToast: vi.fn() }) }));
vi.mock('@tschk/moonshine-next/navigation', () => {
  const router = { push: session.push, replace: () => {}, back: () => {} };
  return { useRouter: () => router };
});
vi.mock('@tschk/moonshine-next/image', () => ({ default: () => null }));

import { AppForm } from '@/components/apps/AppForm';
import { ProtectedRoute } from '@/components/auth/ProtectedRoute';

const refresh = vi.fn(() => session.refresh());

beforeEach(() => {
  vi.spyOn(console, 'error').mockImplementation(() => {});
  session.push.mockClear();
  refresh.mockClear();
  session.user = { uid: 'made-up', getIdToken: refresh };
  window.history.replaceState(null, '', '/apps/new');
  vi.stubGlobal(
    'fetch',
    vi.fn(async () =>
      Response.json({ detail: 'Invalid authorization token' }, { status: 401 }),
    ),
  );
});

const open = () =>
  render(
    <ProtectedRoute>
      <AppForm mode="create" />
    </ProtectedRoute>,
  );

it('leads to sign-in and back when the session is over', async () => {
  session.refresh = async () => {
    session.user = null;
    act(() => session.changed());
    throw new Error('auth/user-token-expired');
  };
  open();
  await waitFor(() =>
    expect(session.push).toHaveBeenCalledWith('/login?next=%2Fapps%2Fnew'),
  );
  expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull();
  // The reads of one page ask Firebase once.
  expect(refresh).toHaveBeenCalledTimes(1);
  expect(refresh).toHaveBeenCalledWith(true);
});

it.each([
  ['accepts the session', async () => 'new token'],
  ['cannot be reached', () => Promise.reject(new Error('auth/network-request-failed'))],
])('stays on the page with a retry when Firebase %s', async (_, answer) => {
  session.refresh = answer;
  open();
  expect(await screen.findByRole('button', { name: 'Retry' })).toBeVisible();
  expect(session.push).not.toHaveBeenCalled();
});
