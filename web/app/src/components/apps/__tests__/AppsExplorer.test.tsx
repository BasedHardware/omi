import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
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
vi.mock('@/lib/api', () => api);

import { AppDetail } from '../AppDetail';
import { AppsExplorer } from '../AppsExplorer';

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
});
