import { createElement } from 'react';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * `AuthProvider` starts at `loading: true` and only leaves it when the auth
 * subscription reports a state. `ProtectedRoute` renders a full-screen spinner
 * for the whole of `loading`, so a subscription that never reports is a blank
 * app, not a degraded one.
 *
 * That is the shape of a local preview build: `.env.local` carries the
 * `preview` / `preview.local` placeholders `lib/firebase.ts` recognises, no
 * Firebase app is created, and every route — including `/login`, which ships a
 * "Sign-in is not configured in this local preview." message for exactly this
 * case — sits on the spinner.
 */

const PREVIEW_ENV = {
  NEXT_PUBLIC_FIREBASE_API_KEY: 'preview',
  NEXT_PUBLIC_FIREBASE_AUTH_DOMAIN: 'preview.local',
  NEXT_PUBLIC_FIREBASE_PROJECT_ID: 'preview',
  NEXT_PUBLIC_FIREBASE_STORAGE_BUCKET: 'preview',
  NEXT_PUBLIC_FIREBASE_MESSAGING_SENDER_ID: 'preview',
  NEXT_PUBLIC_FIREBASE_APP_ID: 'preview',
};

const CONFIGURED_ENV = {
  NEXT_PUBLIC_FIREBASE_API_KEY: 'test-api-key',
  NEXT_PUBLIC_FIREBASE_AUTH_DOMAIN: 'test.firebaseapp.com',
  NEXT_PUBLIC_FIREBASE_PROJECT_ID: 'test-project',
  NEXT_PUBLIC_FIREBASE_STORAGE_BUCKET: 'test-project.appspot.com',
  NEXT_PUBLIC_FIREBASE_MESSAGING_SENDER_ID: '1234567890',
  NEXT_PUBLIC_FIREBASE_APP_ID: '1:1234567890:web:abcdef',
};

const firebaseAuth = vi.hoisted(() => ({
  onAuthStateChanged: vi.fn(
    (_auth: unknown, _callback: (user: unknown) => void): (() => void) =>
      () => {},
  ),
  getRedirectResult: vi.fn(async (): Promise<unknown> => null),
}));

vi.mock('firebase/app', () => ({
  initializeApp: () => ({ name: 'test-app' }),
  getApps: () => [],
}));

vi.mock('firebase/auth', () => ({
  getAuth: () => ({}),
  GoogleAuthProvider: class {
    setCustomParameters() {}
  },
  OAuthProvider: class {
    addScope() {}
  },
  signInWithPopup: vi.fn(),
  signInWithRedirect: vi.fn(),
  getRedirectResult: firebaseAuth.getRedirectResult,
  signOut: vi.fn(),
  onAuthStateChanged: firebaseAuth.onAuthStateChanged,
}));

vi.mock('firebase/messaging', () => ({
  getMessaging: vi.fn(),
  getToken: vi.fn(),
  onMessage: vi.fn(),
  isSupported: async () => false,
}));

vi.mock('@/lib/analytics/posthog', () => ({
  PostHogManager: {
    init: vi.fn(),
    identify: vi.fn(),
    track: vi.fn(),
    reset: vi.fn(),
  },
}));

function stubEnvironment(values: Record<string, string>): void {
  for (const [key, value] of Object.entries(values)) vi.stubEnv(key, value);
}

async function renderProvider() {
  const { AuthProvider, useAuth } = await import('../AuthProvider');

  function Probe() {
    const { user, loading, redirectSignInError } = useAuth();
    const code =
      typeof redirectSignInError === 'object' &&
      redirectSignInError !== null &&
      'code' in redirectSignInError
        ? String((redirectSignInError as { code: unknown }).code)
        : 'none';
    return createElement(
      'div',
      { 'data-testid': 'probe' },
      `${loading ? 'loading' : 'settled'}:${user?.uid ?? 'anonymous'}:${code}`,
    );
  }

  render(createElement(AuthProvider, null, createElement(Probe)));
  return screen.getByTestId('probe');
}

beforeEach(() => {
  vi.resetModules();
  firebaseAuth.onAuthStateChanged.mockClear();
  firebaseAuth.getRedirectResult.mockReset().mockResolvedValue(null);
});

afterEach(() => {
  cleanup();
  vi.unstubAllEnvs();
});

describe('AuthProvider', () => {
  it('settles as signed out when the preview placeholders leave Firebase unconfigured', async () => {
    stubEnvironment(PREVIEW_ENV);

    const probe = await renderProvider();

    await waitFor(() => expect(probe).toHaveTextContent('settled:anonymous'));
    expect(firebaseAuth.onAuthStateChanged).not.toHaveBeenCalled();
  });

  it('reports the signed-in user when Firebase is configured', async () => {
    stubEnvironment(CONFIGURED_ENV);
    firebaseAuth.onAuthStateChanged.mockImplementation((_auth, callback) => {
      callback({ uid: 'user-1' });
      return () => {};
    });

    const probe = await renderProvider();

    await waitFor(() => expect(probe).toHaveTextContent('settled:user-1'));
    expect(firebaseAuth.onAuthStateChanged).toHaveBeenCalledTimes(1);
  });

  it('tells analytics about every auth change before anything renders for it', async () => {
    stubEnvironment(CONFIGURED_ENV);
    let notify = (_user: unknown) => {};
    firebaseAuth.onAuthStateChanged.mockImplementation((_auth, callback) => {
      notify = callback;
      callback({ uid: 'user-1' });
      return () => {};
    });
    const { PostHogManager } = await import('@/lib/analytics/posthog');
    const seen: string[] = [];
    vi.mocked(PostHogManager.identify).mockImplementation((uid) => {
      seen.push(`identify ${uid} on ${screen.queryByTestId('probe')?.textContent}`);
    });
    vi.mocked(PostHogManager.reset).mockImplementation(() => {
      seen.push(`reset on ${screen.queryByTestId('probe')?.textContent}`);
    });

    const probe = await renderProvider();
    act(() => notify({ uid: 'user-2' }));
    expect(probe).toHaveTextContent('settled:user-2');
    act(() => notify(null));

    expect(seen).toEqual([
      'identify user-1 on loading:anonymous:none',
      'identify user-2 on settled:user-1:none',
      'reset on settled:user-2:none',
    ]);
  });

  it('closes the notifications of a sign-in that ended', async () => {
    stubEnvironment(CONFIGURED_ENV);
    const close = vi.fn();
    vi.stubGlobal(
      'Notification',
      class {
        close = close;
      },
    );
    let notify = (_user: unknown) => {};
    firebaseAuth.onAuthStateChanged.mockImplementation((_auth, callback) => {
      notify = callback;
      callback({ uid: 'user-1' });
      return () => {};
    });

    await renderProvider();
    (await import('@/lib/pageNotifications')).showPageNotification('message', {});
    expect(close).not.toHaveBeenCalled();
    act(() => notify(null));
    expect(close).toHaveBeenCalledOnce();
    vi.unstubAllGlobals();
  });

  it('leaves the identity to the auth change when signing out', async () => {
    stubEnvironment(CONFIGURED_ENV);
    firebaseAuth.onAuthStateChanged.mockImplementation((_auth, callback) => {
      callback({ uid: 'user-1' });
      return () => {};
    });
    const { PostHogManager } = await import('@/lib/analytics/posthog');
    vi.mocked(PostHogManager.reset).mockClear();
    const { AuthProvider, useAuth } = await import('../AuthProvider');
    let signOut = async () => {};
    function Grab() {
      signOut = useAuth().signOut;
      return null;
    }
    render(createElement(AuthProvider, null, createElement(Grab)));

    await act(() => signOut());

    expect(PostHogManager.track).toHaveBeenCalledWith('Sign Out');
    expect(PostHogManager.reset).not.toHaveBeenCalled();
  });

  it('surfaces a redirect sign-in that came back without a session', async () => {
    stubEnvironment(CONFIGURED_ENV);
    firebaseAuth.getRedirectResult.mockRejectedValueOnce({
      code: 'auth/redirect-cancelled-by-user',
    });

    const probe = await renderProvider();

    await waitFor(() =>
      expect(probe).toHaveTextContent('auth/redirect-cancelled-by-user'),
    );
  });

  it('counts a sign-in that completed by redirect', async () => {
    stubEnvironment(CONFIGURED_ENV);
    firebaseAuth.getRedirectResult.mockResolvedValueOnce({ user: { uid: 'user-2' } });
    const { PostHogManager } = await import('@/lib/analytics/posthog');

    await renderProvider();

    await waitFor(() =>
      expect(PostHogManager.track).toHaveBeenCalledWith('Sign In Completed', {
        method: 'redirect',
      }),
    );
  });
});
