import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';

const { getRecordingPermission, getTrainingDataOptIn, setTrainingDataOptIn } = vi.hoisted(
  () => ({
    getRecordingPermission: vi.fn(async () => ({ enabled: false })),
    getTrainingDataOptIn: vi.fn(async () => ({ opted_in: true })),
    setTrainingDataOptIn: vi.fn(async (_optIn: boolean) => {}),
  }),
);

vi.mock('@tschk/moonshine-next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams('section=privacy'),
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
  useAuth: () => ({
    user: { uid: 'user-1', email: 'user@example.com', displayName: 'User' },
    signOut: vi.fn(),
  }),
}));
vi.mock('@/components/ui/Toast', () => ({ useToast: () => ({ showToast }) }));
vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  getRecordingPermission,
  getTrainingDataOptIn,
  setTrainingDataOptIn,
}));

const { showToast } = vi.hoisted(() => ({ showToast: vi.fn() }));

import { SettingsPage } from '@/components/settings/SettingsPage';

async function trainingDataToggle() {
  const label = await screen.findByText('Training Data');
  let row = label.parentElement;
  while (row && !row.querySelector('button')) row = row.parentElement;
  return within(row!).getByRole('button');
}

describe('Settings > Privacy > Training Data', () => {
  beforeEach(() => {
    getTrainingDataOptIn.mockClear();
    setTrainingDataOptIn.mockClear();
  });

  it('does not send another opt-in request when an opted-in user switches it off', async () => {
    render(<SettingsPage />);
    const toggle = await trainingDataToggle();
    await waitFor(() => expect(toggle.className).toContain('bg-text-primary'));

    fireEvent.click(toggle);

    expect(setTrainingDataOptIn).not.toHaveBeenCalled();
  });

  it('still sends the opt-in request when a user switches it on', async () => {
    getTrainingDataOptIn.mockResolvedValueOnce({ opted_in: false });
    render(<SettingsPage />);
    const toggle = await trainingDataToggle();
    await waitFor(() => expect(getTrainingDataOptIn).toHaveBeenCalled());

    fireEvent.click(toggle);

    await waitFor(() => expect(setTrainingDataOptIn).toHaveBeenCalledWith(true));
  });

  it('does not show a setting that failed to load as off', async () => {
    getRecordingPermission.mockRejectedValueOnce(new Error('offline'));
    getTrainingDataOptIn.mockRejectedValueOnce(new Error('offline'));
    render(<SettingsPage />);

    expect(await screen.findAllByText('Could not load this setting')).toHaveLength(2);
    expect(screen.getByRole('button', { name: 'Store Recordings' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Training Data' })).toBeDisabled();
  });

  it('says so when the server refuses a setting', async () => {
    getTrainingDataOptIn.mockResolvedValueOnce({ opted_in: false });
    setTrainingDataOptIn.mockRejectedValueOnce(new Error('offline'));
    render(<SettingsPage />);
    const toggle = await trainingDataToggle();

    fireEvent.click(toggle);

    await waitFor(() =>
      expect(showToast).toHaveBeenCalledWith(
        'Failed to save setting. Please try again.',
        'error',
      ),
    );
    expect(toggle).toHaveAttribute('aria-pressed', 'false');
  });
});
