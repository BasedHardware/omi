import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { useEffect, useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

type TestUser = { uid: string; getIdToken: () => Promise<string> };

const auth = vi.hoisted(() => ({
  currentUser: null as unknown,
  notify: (_user: unknown) => {},
}));

vi.mock('firebase/app', () => ({
  initializeApp: () => ({ name: 'test-app' }),
  getApps: () => [],
}));
vi.mock('firebase/auth', () => ({
  getAuth: () => auth,
  GoogleAuthProvider: class {
    setCustomParameters() {}
  },
  OAuthProvider: class {
    addScope() {}
  },
  signInWithPopup: vi.fn(),
  signInWithRedirect: vi.fn(),
  getRedirectResult: vi.fn(async () => null),
  signOut: vi.fn(),
  onAuthStateChanged: (_auth: unknown, callback: (user: unknown) => void) => {
    auth.notify = callback;
    callback(auth.currentUser);
    return () => {};
  },
}));
vi.mock('firebase/messaging', () => ({
  getMessaging: vi.fn(),
  getToken: vi.fn(),
  onMessage: vi.fn(),
  isSupported: async () => false,
}));
vi.mock('@/lib/analytics/posthog', () => ({
  PostHogManager: { init: vi.fn(), identify: vi.fn(), track: vi.fn(), reset: vi.fn() },
}));
vi.mock('@tschk/moonshine-next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
  usePathname: () => '/conversations',
}));
vi.mock('@/lib/clientDevice', () => ({ getWebDeviceIdHash: async () => null }));

const user = (uid: string): TestUser => ({ uid, getIdToken: async () => uid });

/** Every answer names the account whose token asked, after `gate` opens. */
let gate: Promise<void>;
let asked: string[];

function answer(path: string, owner: string): unknown {
  if (path.startsWith('/api/proxy/v1/conversations?'))
    return [
      {
        id: `${owner}-row`,
        structured: { title: `list of ${owner}` },
        created_at: '2026-01-01T00:00:00Z',
      },
    ];
  return { id: 'shared', owner };
}

async function setUp() {
  for (const key of [
    'API_KEY',
    'AUTH_DOMAIN',
    'PROJECT_ID',
    'STORAGE_BUCKET',
    'MESSAGING_SENDER_ID',
    'APP_ID',
  ])
    vi.stubEnv(`NEXT_PUBLIC_FIREBASE_${key}`, 'test');
  const { AuthProvider } = await import('../AuthProvider');
  const { ProtectedRoute } = await import('../ProtectedRoute');
  const { useConversations } = await import('@/hooks/useConversations');
  const { getConversation } = await import('@/lib/api');

  function Screen() {
    const { conversations } = useConversations();
    const [detail, setDetail] = useState('none');
    useEffect(() => {
      getConversation('shared').then(
        (row) => setDetail((row as unknown as { owner: string }).owner),
        () => {},
      );
    }, []);
    return (
      <div data-testid="screen">
        {conversations.map((row) => row.structured.title).join()}|detail of {detail}
      </div>
    );
  }
  render(
    <AuthProvider>
      <ProtectedRoute>
        <Screen />
      </ProtectedRoute>
    </AuthProvider>,
  );
}

const change = (next: TestUser | null) =>
  act(async () => {
    auth.currentUser = next;
    auth.notify(next);
  });

const shows = (text: string) =>
  waitFor(() => expect(screen.getByTestId('screen')).toHaveTextContent(text));

beforeEach(() => {
  vi.resetModules();
  sessionStorage.clear();
  localStorage.clear();
  auth.currentUser = user('first');
  gate = Promise.resolve();
  asked = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init: RequestInit) => {
      const owner = new Headers(init.headers)
        .get('Authorization')!
        .replace('Bearer ', '');
      asked.push(owner);
      await gate;
      return new Response(JSON.stringify(answer(url, owner)), { status: 200 });
    }),
  );
});

afterEach(async () => {
  await change(null); // cancels the delayed storage write before the next test
  cleanup();
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

describe('account change', () => {
  it('loads every sign-in from the server', async () => {
    await setUp();
    await shows('list of first|detail of first');
    await change(null);
    expect(screen.queryByTestId('screen')).toBeNull();
    await change(user('second'));
    await shows('list of second|detail of second');
  });

  it('starts the screens over when the account changes', async () => {
    await setUp();
    await shows('list of first|detail of first');
    await change(user('second'));
    await shows('list of second|detail of second');
  });

  it('keeps an answer within the sign-in that asked', async () => {
    let open = () => {};
    gate = new Promise((done) => (open = done));
    await setUp();
    await waitFor(() => expect(asked).toEqual(['first', 'first']));
    await change(null);
    gate = new Promise(() => {}); // the next account's own requests stay in flight
    await change(user('second'));
    await act(async () => {
      open();
      await new Promise((done) => setTimeout(done, 150)); // past the delayed storage write
    });
    expect(screen.getByTestId('screen')).toHaveTextContent('|detail of none');
    expect(sessionStorage.getItem('omi_cache') ?? '').not.toContain('first');
    const { getCache, cacheKeys } = await import('@/lib/cache');
    expect(getCache(cacheKeys.conversations())).toBeNull();
    expect(getCache(cacheKeys.conversation('shared'))).toBeNull();
  });

  it('sends requests only for the cache owner', async () => {
    await setUp();
    await shows('list of first|detail of first');
    const { getConversation, finalizeConversationById } = await import('@/lib/api');
    auth.currentUser = user('second'); // the SDK user and the cache owner differ
    await expect(getConversation('other')).rejects.toThrow();
    await expect(finalizeConversationById('other')).rejects.toThrow();
    expect(asked).not.toContain('second');
    await change(auth.currentUser as TestUser);
    await shows('list of second|detail of second');
  });

  it('ends a longer action with the sign-in that started it', async () => {
    await setUp();
    await shows('list of first|detail of first');
    const { createMcpApiKey, setDeveloperWebhook } = await import('@/lib/api');
    let open = () => {};
    gate = new Promise((done) => (open = done));
    const steps = [
      createMcpApiKey('key'), // reads the default scopes, then creates the key
      setDeveloperWebhook('memory_created', 'https://example.com'),
    ].map((step) => step.then(() => 'went on').catch(() => 'ended'));
    await waitFor(() => expect(asked).toHaveLength(4));
    await change(user('second'));
    open();
    expect(await Promise.all(steps)).toEqual(['ended', 'ended']);
    const created = vi
      .mocked(fetch)
      .mock.calls.filter(([url, init]) => url === '/api/proxy/v1/mcp/keys' && init);
    expect(created).toEqual([]);
  });
});
