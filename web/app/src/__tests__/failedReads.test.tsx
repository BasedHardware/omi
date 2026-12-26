import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import type { ReactElement } from 'react';

/**
 * A read that failed is not an empty account. Each page here runs its own hooks and the
 * real API client; only the server is made up.
 */
vi.mock('@/lib/firebase', () => ({
  getIdToken: async () => 'token',
  auth: { currentUser: { uid: 'made-up' } },
}));
vi.mock('@/lib/clientDevice', () => ({ getWebDeviceIdHash: async () => null }));
vi.mock('@/components/auth/AuthProvider', () => ({
  useAuth: () => ({
    user: { uid: 'made-up', displayName: 'Ada Example' },
    loading: false,
    signOut: vi.fn(),
  }),
}));
vi.mock('@/components/ui/Toast', () => ({ useToast: () => ({ showToast: vi.fn() }) }));
vi.mock('@/components/chat/ChatContext', () => {
  const context = {
    selectedAppId: null,
    selectedChatSessionId: null,
    setContext: () => {},
    chat: { messages: [], loadHistory: async () => {}, streamingText: '' },
  };
  return { useChat: () => context };
});
vi.mock('@/components/chat/ChatComposer', () => ({ ChatComposer: () => null }));
vi.mock('@/hooks/useGeminiLive', () => ({
  useGeminiLive: () => ({ state: 'idle', segments: [], error: null }),
}));
vi.mock('@tschk/moonshine-next/navigation', () => {
  const router = { push: () => {}, replace: () => {}, back: () => {} };
  const query = new URLSearchParams('section=privacy');
  return {
    useRouter: () => router,
    useSearchParams: () => query,
    useParams: () => ({ ref: 'FU-abc123' }),
    usePathname: () => '/',
  };
});
vi.mock('@tschk/moonshine-next/link', () => ({
  default: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));
vi.mock('@tschk/moonshine-next/image', () => ({ default: () => null }));
vi.mock('@tschk/moonshine-next/dynamic', () => ({ default: () => () => null }));
vi.mock('@/moonshine/register-client-route', () => ({
  registerMoonshineRoute: () => {},
}));

import CaseStatusPage from '@/app/case/[ref]/page';
import { AppForm } from '@/components/apps/AppForm';
import { AppsExplorer } from '@/components/apps/AppsExplorer';
import { ConnectedServices } from '@/components/apps/ConnectedServices';
import { GenerateSummaryButton } from '@/components/conversations/GenerateSummaryButton';
import { HomePage } from '@/components/home/HomePage';
import { MemoriesPage } from '@/components/memories/MemoriesPage';
import { ConversationPreviewPanel } from '@/components/recaps/ConversationPreviewPanel';
import { RecapDetailPanel } from '@/components/recaps/RecapDetailPanel';
import { SettingsPage } from '@/components/settings/SettingsPage';
import { TaskHub } from '@/components/tasks/TaskHub';

const app = {
  id: 'app-1',
  name: 'Made-up app',
  capabilities: ['memories'],
  category: 'x',
};
const memoryIds = ['c-1'];

/** The made-up server: the first prefix that fits answers. */
const answers: [string, unknown][] = [
  ['/v1/goals/all', []],
  ['/v1/action-items', { action_items: [], has_more: false }],
  ['/v3/memories', []],
  ['/v1/integrations', []],
  ['/v1/task-integrations', { integrations: {} }],
  ['/v2/apps/search', { data: [app] }],
  [
    '/v2/apps',
    { groups: [{ capability: { id: 'memories', title: 'Notes' }, data: [app] }] },
  ],
  ['/v1/apps/popular', []],
  ['/v1/app-categories', [{ id: 'x', title: 'X' }]],
  ['/v1/app-capabilities', [{ id: 'chat', title: 'Chat' }]],
  ['/v1/app/proactive-notification-scopes', []],
  ['/v1/app/plans', [{ id: 'monthly_recurring', title: 'Monthly' }]],
  [
    '/v1/users/daily-summaries/r-1',
    { id: 'r-1', date: '2026-12-01', headline: 'A made-up day', overview: '', stats: {} },
  ],
  [
    '/v1/conversations/c-1',
    { id: 'c-1', structured: { title: 'Made-up talk', overview: '' }, apps_results: [] },
  ],
  [
    '/v1/conversations/c-2',
    { id: 'c-2', structured: { title: 'Second talk', overview: '' }, apps_results: [] },
  ],
  [
    '/v1/goals',
    { id: 'g-1', title: 'Walk every day', target_value: 1, current_value: 0 },
  ],
  [
    '/v1/fair-use/case',
    { case_ref: 'FU-abc123', stage: 'none', message: '', created_at: '', updated_at: '' },
  ],
  ['/v1/users/store-recording-permission', { store_recording_permission: true }],
  ['/v1/users/training-data-opt-in', { opted_in: false }],
];
let failing: string[] = [];
let status = 503;
let requests: string[] = [];

beforeEach(() => {
  failing = [];
  status = 503;
  requests = [];
  vi.spyOn(console, 'error').mockImplementation(() => {});
  Element.prototype.scrollIntoView = vi.fn();
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const path = String(input).replace(/^\/api\/proxy(\/public)?/, '');
      requests.push(`${init?.method ?? 'GET'} ${path}`);
      if (failing.some((prefix) => path.startsWith(prefix)))
        return new Response('{}', { status });
      const answer = answers.find(([prefix]) => path.startsWith(prefix));
      return Response.json(answer ? answer[1] : {});
    }),
  );
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const openTemplates = async () => fireEvent.click(await screen.findByRole('button'));

type Page = {
  page: string;
  node: () => ReactElement;
  fails: string;
  what: string;
  /** Said of an account that has nothing. */
  empty: RegExp;
  open?: () => Promise<unknown>;
};

const pages: Page[] = [
  {
    page: 'goals on Home',
    node: () => <HomePage />,
    fails: '/v1/goals/all',
    what: 'your goals',
    empty: /Set a goal and Omi will track/,
  },
  {
    page: 'tasks',
    node: () => <TaskHub />,
    fails: '/v1/action-items',
    what: 'your tasks',
    empty: /No tasks yet/,
  },
  {
    page: 'memories',
    node: () => <MemoriesPage />,
    fails: '/v3/memories',
    what: 'your memories',
    empty: /No memories yet|Total Memories/,
  },
  {
    page: 'external services',
    node: () => <ConnectedServices />,
    fails: '/v1/integrations',
    what: 'external services',
    empty: /0 of 0 connected/,
  },
  {
    page: 'note templates',
    node: () => (
      <GenerateSummaryButton
        conversationId="c-1"
        suggestedAppIds={[]}
        existingAppResults={[]}
      />
    ),
    open: openTemplates,
    fails: '/v2/apps',
    what: 'templates',
    empty: /No templates available/,
  },
  {
    page: 'app form',
    node: () => <AppForm mode="create" />,
    fails: '/v1/app/plans',
    what: 'the app options',
    empty: /App Name/,
  },
  {
    page: 'recap',
    node: () => <RecapDetailPanel recapId="r-1" onBack={() => {}} />,
    fails: '/v1/users/daily-summaries/r-1',
    what: 'this recap',
    empty: /Recap not found/,
  },
  {
    page: 'conversations behind a recap',
    node: () => (
      <ConversationPreviewPanel
        conversationIds={memoryIds}
        isOpen
        onClose={() => {}}
        onOpenFull={() => {}}
      />
    ),
    fails: '/v1/conversations/c-1',
    what: 'some conversations',
    empty: /No conversations found/,
  },
  {
    page: 'fair-use case',
    node: () => <CaseStatusPage />,
    fails: '/v1/fair-use/case',
    what: 'this case',
    empty: /Case Not Found/,
  },
];

it.each(pages)(
  'says that $page could not be read, and reads again on Retry',
  async ({ node, fails, what, empty, open }) => {
    failing = [fails];
    render(node());
    await open?.();

    await screen.findByText(`Couldn’t load ${what}`);
    expect(screen.queryByText(empty)).toBeNull();

    failing = [];
    const before = requests.length;
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() =>
      expect(requests.slice(before).some((r) => r.startsWith(`GET ${fails}`))).toBe(true),
    );
    await waitFor(() => expect(screen.queryByText(/couldn’t load/i)).toBeNull());
  },
);

it('still says not found when the server says that a recap or case is gone', async () => {
  failing = ['/v1/users/daily-summaries', '/v1/fair-use/case'];
  status = 404;
  render(<RecapDetailPanel recapId="r-1" onBack={() => {}} />);
  render(<CaseStatusPage />);
  expect(await screen.findByText('Recap not found')).toBeVisible();
  expect(await screen.findByText('Case Not Found')).toBeVisible();
  expect(screen.queryByText(/couldn’t load/i)).toBeNull();
});

it('offers the app catalog again when its first read failed', async () => {
  failing = ['/v2/apps'];
  render(<AppsExplorer />);
  await screen.findByText('Couldn’t load apps');
  failing = [];
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByText('Made-up app')).toBeVisible();
});

it('shows no privacy switch it could not read, so a tap cannot send a choice', async () => {
  failing = ['/v1/users/store-recording-permission', '/v1/users/training-data-opt-in'];
  render(<SettingsPage />);
  await screen.findByText('Couldn’t load these settings');
  expect(screen.queryByText('Store Recordings')).toBeNull();
  expect(screen.queryByText('Training Data')).toBeNull();

  // One line for both; a retry reads whatever is still not known.
  failing = ['/v1/users/store-recording-permission'];
  requests = [];
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByText('Training Data')).toBeVisible();
  expect(await screen.findByText('Couldn’t load Store Recordings')).toBeVisible();

  failing = [];
  requests = [];
  const retry = screen.getByRole('button', { name: 'Retry' });
  await waitFor(() => expect(retry).toBeEnabled());
  fireEvent.click(retry);
  expect(await screen.findByText('Store Recordings')).toBeVisible();
  expect(requests).toEqual(['GET /v1/users/store-recording-permission']);
  expect(screen.queryByText(/couldn’t load/i)).toBeNull();
  expect(requests.filter((request) => !request.startsWith('GET'))).toEqual([]);
});

it('shows a goal set after the list could not be read, beside the retry', async () => {
  failing = ['/v1/goals/all'];
  render(<HomePage />);
  await screen.findByText('Couldn’t load your goals');
  fireEvent.click(screen.getByRole('button', { name: 'Set a goal' }));
  fireEvent.change(await screen.findByPlaceholderText('Read 12 books this year'), {
    target: { value: 'Walk every day' },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Set goal' }));
  expect(await screen.findByText('Walk every day')).toBeVisible();
  expect(screen.getByText('Couldn’t load your goals')).toBeVisible();
});

// The panel fades its rows in, which jsdom never finishes: only their presence is checked.
it('keeps the conversations it has while it reads the failed ones again', async () => {
  const both = ['c-1', 'c-2'];
  failing = ['/v1/conversations/c-2'];
  render(
    <ConversationPreviewPanel
      conversationIds={both}
      isOpen
      onClose={() => {}}
      onOpenFull={() => {}}
    />,
  );
  await screen.findByText('Couldn’t load some conversations');
  expect(screen.getByText('Made-up talk')).toBeInTheDocument();

  failing = [];
  requests = [];
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(screen.getByText('Made-up talk')).toBeInTheDocument();
  expect(await screen.findByText('Second talk')).toBeInTheDocument();
  expect(screen.getByText('Made-up talk')).toBeInTheDocument();
  expect(requests).toHaveLength(1);
  expect(screen.queryByText(/couldn’t load/i)).toBeNull();
});

it('does not call a case missing while it is read again', async () => {
  failing = ['/v1/fair-use/case'];
  render(<CaseStatusPage />);
  await screen.findByText('Couldn’t load this case');
  failing = [];
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(screen.queryByText('Case Not Found')).toBeNull();
  expect(await screen.findByText('FU-abc123')).toBeVisible();
});
