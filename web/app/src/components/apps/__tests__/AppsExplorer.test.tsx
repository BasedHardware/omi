import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { App } from '@/types/apps';

vi.mock('@tschk/moonshine-next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock('@tschk/moonshine-next/link', () => ({
  default: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));
vi.mock('@tschk/moonshine-next/image', () => ({
  default: (props: Record<string, unknown>) => <img {...props} alt="" />,
}));
vi.mock('@/components/auth/AuthProvider', () => ({
  useAuth: () => ({ user: { uid: 'user-1' } }),
}));
vi.mock('@/components/ui/Toast', () => ({ useToast: () => ({ showToast }) }));
vi.mock('../ConnectedServices', () => ({ ConnectedServices: () => null }));

const showToast = vi.hoisted(() => vi.fn());
const api = vi.hoisted(() => ({
  getAppsGrouped: vi.fn(async () => ({ groups: [] })),
  getPopularApps: vi.fn(async () => []),
  getAppCategories: vi.fn(async () => []),
  getAppCapabilities: vi.fn(async () => []),
  searchApps: vi.fn(),
  getApp: vi.fn(),
  enableApp: vi.fn(async () => ({ status: 'ok' })),
  disableApp: vi.fn(async () => ({ status: 'ok' })),
  reEnableApp: vi.fn(),
}));
vi.mock('@/lib/api', async (importOriginal) => {
  const { ApiHttpError, errorDetail } = await importOriginal<
    typeof import('@/lib/api')
  >();
  return { ...api, ApiHttpError, errorDetail };
});

import { AppCard } from '../AppCard';
import { AppDetail } from '../AppDetail';
import { AppsExplorer } from '../AppsExplorer';
import { ApiHttpError } from '@/lib/api';

const app = (id: string, name: string, extra: Partial<App> = {}): App => ({
  id,
  name,
  description: '',
  category: 'utilities',
  capabilities: [],
  enabled: false,
  ...extra,
});

beforeEach(() => {
  vi.clearAllMocks();
  api.searchApps.mockResolvedValue({ data: [] });
});
afterEach(cleanup);

describe('AppsExplorer', () => {
  it('lists an app installed from its own page', async () => {
    const { unmount } = render(<AppsExplorer />);
    fireEvent.click(screen.getByRole('button', { name: 'Installed' }));
    await screen.findByText('No installed apps yet');
    unmount();

    api.getApp.mockResolvedValue(app('tea', 'Tea Timer'));
    const detail = render(<AppDetail appId="tea" />);
    fireEvent.click(await screen.findByRole('button', { name: 'Install' }));
    await screen.findByRole('button', { name: 'Uninstall' });
    detail.unmount();

    api.searchApps.mockResolvedValue({ data: [app('tea', 'Tea Timer')] });
    render(<AppsExplorer />);
    fireEvent.click(screen.getByRole('button', { name: 'Installed' }));
    await waitFor(() => expect(screen.getByText('Tea Timer')).toBeInTheDocument());
  });

  const refusal = 'This app requires a paid subscription.';

  it('says why an install was refused and links to the purchase', async () => {
    api.enableApp.mockRejectedValueOnce(
      new ApiHttpError(403, 'API error: 403', undefined, refusal),
    );
    const payment_link = 'https://pay.test/app';
    api.getApp.mockResolvedValue(
      app('paid', 'Paid App', { is_paid: true, price: 5, payment_link }),
    );
    render(<AppDetail appId="paid" />);
    expect(await screen.findByRole('link', { name: 'Purchase' })).toHaveAttribute(
      'href',
      payment_link,
    );
    expect(screen.getByText('$5.00')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Install' }));
    expect(await screen.findByRole('alert')).toHaveTextContent(refusal);
  });

  it('says why an install from a card was refused', async () => {
    api.enableApp.mockRejectedValueOnce(
      new ApiHttpError(403, 'API error: 403', undefined, refusal),
    );
    render(<AppCard app={app('paid', 'Paid App')} />);
    fireEvent.click(screen.getByRole('button', { name: 'Install' }));
    await waitFor(() => expect(showToast).toHaveBeenCalledWith(refusal, 'error'));
  });

  it('shows the newest search even when an older one answers later', async () => {
    let answerOld!: (value: unknown) => void;
    api.searchApps.mockImplementation(({ q }: { q?: string }) =>
      q === 'old'
        ? new Promise((resolve) => (answerOld = resolve))
        : Promise.resolve({ data: [app('new', 'New Result')] }),
    );
    render(<AppsExplorer />);
    const search = screen.getByRole('textbox', { name: 'Search apps...' });
    fireEvent.change(search, { target: { value: 'old' } });
    await waitFor(() => expect(api.searchApps).toHaveBeenCalled());
    fireEvent.change(search, { target: { value: 'new' } });
    await screen.findByText('New Result');
    await act(async () => answerOld({ data: [app('old', 'Old Result')] }));
    expect(screen.getByText('New Result')).toBeInTheDocument();
    expect(screen.queryByText('Old Result')).toBeNull();
  });

  it('does not call a failed search or tab empty', async () => {
    api.searchApps.mockRejectedValue(new Error('offline'));
    render(<AppsExplorer />);
    fireEvent.click(screen.getByRole('button', { name: 'My Apps' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load apps');
    expect(screen.queryByText('No apps created yet')).toBeNull();
    fireEvent.change(screen.getByRole('textbox', { name: 'Search apps...' }), {
      target: { value: 'tea' },
    });
    await waitFor(() =>
      expect(api.searchApps).toHaveBeenCalledWith(expect.objectContaining({ q: 'tea' })),
    );
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load apps');
    expect(screen.queryByText('No apps match your search')).toBeNull();
  });
});
