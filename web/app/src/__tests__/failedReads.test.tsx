import {
  act,
  fireEvent,
  render,
  renderHook,
  screen,
  waitFor,
} from '@testing-library/react';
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
import { useChat } from '@/hooks/useChat';
import { useActionItems } from '@/hooks/useActionItems';
import { invalidateCache, invalidationPatterns } from '@/lib/cache';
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
let taskPage: ((offset: number) => Response) | undefined;
let failing: string[] = [];
let status = 503;
let requests: string[] = [];

beforeEach(() => {
  taskPage = undefined;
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
      if (taskPage && path.startsWith('/v1/action-items?'))
        return taskPage(
          Number(new URL(path, 'https://example.test').searchParams.get('offset')),
        );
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

const task = (description: string) => ({
  id: description.replaceAll(' ', '-'),
  description,
  completed: false,
});
const partial = [task('Known task')];

it.each([
  { name: 'Tasks', page: <TaskHub />, empty: /No tasks yet/ },
  { name: 'Home', page: <HomePage />, empty: /Nothing's waiting on you/ },
])(
  '$name distinguishes complete, more, unavailable and interrupted task reads',
  async ({ name, page, empty }) => {
    for (const [reason, response] of [
      ['unavailable', () => new Response('{}', { status: 503 })],
      [
        'partial',
        () => Response.json({ action_items: partial, has_more: true, truncated: true }),
      ],
      [
        'empty but truncated',
        () =>
          Response.json(
            { action_items: [] },
            {
              headers: { 'X-Omi-List-Truncated': 'true' },
            },
          ),
      ],
    ] as const) {
      taskPage = response;
      requests = [];
      const view = render(page);
      await screen.findByText('Couldn’t load your tasks');
      expect(screen.queryByText(empty), reason).toBeNull();
      expect(requests.filter((r) => r.includes('/action-items?'))).toHaveLength(1);
      taskPage = () => Response.json({ action_items: [], has_more: false });
      fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
      expect(await screen.findByText(empty)).toBeInTheDocument();
      expect(screen.queryByText('Couldn’t load your tasks')).toBeNull();
      view.unmount();
    }

    const offsets: number[] = [];
    taskPage = (offset) => {
      offsets.push(offset);
      // The server filters invisible rows after applying its offset and limit.
      return Response.json({
        action_items:
          offset === 1000
            ? [task('Later still')]
            : offset
            ? [task('Later task')]
            : partial,
        has_more: offset < 1000,
      });
    };
    const location = window.location.href;
    if (name === 'Tasks') window.history.replaceState(null, '', '?highlight=Later-still');
    render(page);
    window.history.replaceState(null, '', location);
    if (name === 'Tasks') fireEvent.click(screen.getByRole('button', { name: 'List' }));
    await screen.findByText('Known task');
    if (name === 'Tasks') {
      const search = screen.getByRole('textbox', { name: 'Search tasks...' });
      fireEvent.change(search, { target: { value: 'Later' } });
      expect(await screen.findByText('Later task')).toBeInTheDocument();
      expect(offsets).toEqual([0, 500]);
      fireEvent.change(search, { target: { value: 'Later still' } });
      expect(screen.queryByText(/No tasks match/)).toBeNull();
      await act(async () => {
        fireEvent.click(screen.getByRole('button', { name: 'Load more results' }));
      });
      expect(screen.getByText('Later still')).toBeInTheDocument();
      expect(search).toHaveValue('Later still');
      expect(offsets).toEqual([0, 500, 1000]);
      expect(screen.queryByText('Load more results')).toBeNull();
    } else {
      expect(offsets).toEqual([0]);
      expect(screen.getByRole('link', { name: 'Load more results' })).toHaveAttribute(
        'href',
        '/tasks',
      );
    }
  },
);

it('focuses a highlighted task on a later page when the user has not started searching', async () => {
  const location = window.location.href;
  window.history.replaceState(null, '', '?highlight=Later-still');
  taskPage = (offset) =>
    Response.json({
      action_items: offset === 1000 ? [task('Later still')] : partial,
      has_more: offset < 1000,
    });
  render(<TaskHub />);
  window.history.replaceState(null, '', location);
  fireEvent.click(await screen.findByText('Load more results'));
  await screen.findByText('Later still');
  await waitFor(() =>
    expect(Element.prototype.scrollIntoView).toHaveBeenCalledWith({
      behavior: 'smooth',
      block: 'nearest',
    }),
  );
});

it('reads one older chat page on demand, retaining newer rows across failure and retry', async () => {
  const rows = Array.from({ length: 101 }, (_, i) => ({ id: String(101 - i) }));
  const fetchPage = vi
    .fn()
    .mockImplementationOnce(async (url: string) => {
      const limit = new URL(url, 'https://example.test').searchParams.get('limit');
      return Response.json(rows.slice(0, Number(limit ?? 100)));
    })
    .mockResolvedValueOnce(new Response('{}', { status: 503 }))
    .mockResolvedValueOnce(Response.json([rows[99], rows[100]]));
  vi.stubGlobal('fetch', fetchPage);
  const { result } = renderHook(() => useChat({ chatSessionId: 'session' }));
  await act(() => result.current.loadHistory());
  expect(fetchPage).toHaveBeenCalledTimes(1);
  expect(result.current.messages).toHaveLength(100);
  expect(result.current.historyStatus).toBe('more');
  await act(() => result.current.loadOlder());
  expect(result.current.historyStatus).toBe('unavailable');
  expect(result.current.messages).toHaveLength(100);
  await act(() => result.current.loadOlder());
  expect(result.current.historyStatus).toBe('complete');
  expect(result.current.messages.map((m) => m.id)).toEqual(
    rows.reverse().map((m) => m.id),
  );
  expect(fetchPage).toHaveBeenCalledTimes(3);
  for (const [url] of fetchPage.mock.calls.slice(1)) {
    expect(url).toContain('chat_session_id=session');
    expect(url).toContain('offset=100');
  }
});

it.each([
  [0, "Nothing's waiting on you."],
  [6, '2 more in Tasks'],
] as const)(
  'Home knows the open count after %i open tasks followed by completed ones',
  async (open, label) => {
    taskPage = () =>
      Response.json({
        action_items: Array.from({ length: 20 }, (_, i) => ({
          ...task(String(i)),
          completed: i >= open,
        })),
        has_more: true,
      });
    render(<HomePage />);
    expect(await screen.findByText(label)).toBeInTheDocument();
    expect(screen.queryByText('Load more results')).toBeNull();
  },
);

it('keeps a complete dashboard and calendar when refresh fails', async () => {
  vi.stubGlobal('innerWidth', 1280);
  taskPage = () => Response.json({ action_items: partial, has_more: false });
  render(<TaskHub />);
  await screen.findByText('1 pending');
  const calendar = screen.getByText('Sun');
  failing = ['/v1/action-items'];
  act(() => invalidateCache(invalidationPatterns.actionItems));
  await screen.findByText('Couldn’t load your tasks');
  expect(screen.getByText('1 pending')).toBeVisible();
  expect(calendar).toBeVisible();
});

function pagedTasks(count: number) {
  const rows = Array.from({ length: count }, (_, i) => task(String(i)));
  taskPage = (offset) =>
    Response.json({
      action_items: rows.slice(offset, offset + 500),
      has_more: rows.length > offset + 500,
    });
  return rows;
}

it.each(['complete', 'snooze'] as const)(
  'does not skip tasks moved past the page boundary by %s',
  async (action) => {
    const rows = pagedTasks(1200);
    const { result } = renderHook(() => useActionItems());
    await waitFor(() => expect(result.current.items).toHaveLength(1000));
    const ids = rows.splice(0, 3);
    rows.push(...ids);
    await act(() =>
      action === 'complete'
        ? result.current.bulkComplete(ids.map((i) => i.id))
        : result.current.bulkSnooze(
            ids.map((i) => i.id),
            3,
          ),
    );
    await act(() => result.current.loadMore!());
    expect(requests.at(-1)).toContain('offset=997');
    expect(new Set(result.current.items.map((i) => i.id)).size).toBe(1200);
  },
);

it('keeps extra pages across deletes without reloading and continues from the shifted boundary', async () => {
  const rows = pagedTasks(1700);
  const { result } = renderHook(() => useActionItems());
  await waitFor(() => expect(result.current.items).toHaveLength(1000));
  await act(() => result.current.loadMore!());
  for (const row of rows.splice(0, 7)) await act(() => result.current.removeItem(row.id));
  expect(requests.filter((r) => r.startsWith('GET'))).toHaveLength(3);
  expect(result.current.items).toHaveLength(1493);
  await act(() => result.current.loadMore!());
  expect(requests.at(-1)).toContain('offset=1493');
  expect(result.current.items).toEqual(rows);
});

it('keeps the requested page and a tick that overlapped it', async () => {
  const rows = pagedTasks(1200);
  const { result } = renderHook(() => useActionItems());
  await waitFor(() => expect(result.current.items).toHaveLength(1000));
  let release!: () => void;
  const held = new Promise<void>((resolve) => {
    release = resolve;
  });
  const fetchPage = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementationOnce(async (...args) => {
    const page = await fetchPage(...args);
    await held;
    return page;
  });
  let reading!: Promise<void>;
  act(() => {
    reading = result.current.loadMore!();
  });
  await waitFor(() => expect(requests.at(-1)).toContain('offset=1000'));
  await act(() => result.current.toggleComplete('0', true));
  rows.push({ ...rows.shift()!, completed: true });
  await act(async () => {
    release();
    await reading;
  });
  expect(result.current.items).toHaveLength(1200);
  expect(result.current.items.find((i) => i.id === '0')?.completed).toBe(true);
});

it('does not claim that nothing matches beyond the task scan limit', async () => {
  vi.stubGlobal('innerWidth', 390);
  taskPage = (offset) =>
    Response.json({
      action_items:
        offset === 1500
          ? Array.from({ length: 500 }, (_, i) => task(String(i)))
          : partial,
      has_more: offset < 1500,
    });
  render(<TaskHub />);
  await screen.findByText('Known task');
  fireEvent.change(screen.getByRole('textbox', { name: 'Search tasks...' }), {
    target: { value: 'missing' },
  });
  for (const offset of [1000, 1500]) {
    await act(async () => {
      fireEvent.click(screen.getByText('Load more results'));
    });
    expect(requests.at(-1)).toContain('offset=' + offset);
  }
  expect(screen.queryByText(/No tasks match/)).toBeNull();
  expect(screen.queryByText('Load more results')).toBeNull();
});

it('looks past one malformed message skipped by the server', async () => {
  const rows = Array.from({ length: 102 }, (_, i) => ({ id: String(i) }));
  vi.stubGlobal('fetch', async (input: string) => {
    const params = new URL(input, 'https://example.test').searchParams;
    const start = Number(params.get('offset'));
    return Response.json(
      rows
        .slice(start, start + Number(params.get('limit')))
        .filter((row) => row.id !== '5'),
    );
  });
  const { result } = renderHook(() => useChat());
  await act(() => result.current.loadHistory());
  expect(result.current.historyStatus).toBe('more');
  await act(() => result.current.loadOlder());
  expect(result.current.messages).toHaveLength(101);
});
