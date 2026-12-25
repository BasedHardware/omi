import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';

const { showToast, deleteAccount } = vi.hoisted(() => ({
  showToast: vi.fn(),
  deleteAccount: vi.fn(async () => {}),
}));
const { getCustomVocabulary, updateCustomVocabulary } = vi.hoisted(() => ({
  getCustomVocabulary: vi.fn(async (): Promise<string[] | null> => null),
  updateCustomVocabulary: vi.fn(async (_words: string[]) => {}),
}));

vi.mock('@tschk/moonshine-next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams('section=account'),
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
  getCustomVocabulary,
  updateCustomVocabulary,
  deleteAccount,
}));

import { SettingsPage } from '@/components/settings/SettingsPage';

async function addWord(word: string) {
  const input = await screen.findByPlaceholderText('Enter a word or phrase');
  await waitFor(() => expect(getCustomVocabulary).toHaveBeenCalled());
  fireEvent.change(input, { target: { value: word } });
  fireEvent.click(within(input.parentElement!).getByRole('button'));
}

describe('Settings > Account > Custom Vocabulary', () => {
  beforeEach(() => {
    getCustomVocabulary.mockClear();
    updateCustomVocabulary.mockClear();
  });

  it('does not save anything when the load failed', async () => {
    getCustomVocabulary.mockRejectedValueOnce(new Error('offline'));
    render(<SettingsPage />);

    await addWord('omi');

    expect(updateCustomVocabulary).not.toHaveBeenCalled();
  });

  it('does not save anything when the list came back unknown', async () => {
    getCustomVocabulary.mockResolvedValueOnce(null);
    render(<SettingsPage />);

    await addWord('omi');

    expect(updateCustomVocabulary).not.toHaveBeenCalled();
  });

  it('saves the new word alongside the loaded ones', async () => {
    getCustomVocabulary.mockResolvedValueOnce(['alpha']);
    render(<SettingsPage />);

    await addWord('omi');

    await waitFor(() =>
      expect(updateCustomVocabulary).toHaveBeenCalledWith(['alpha', 'omi']),
    );
  });
});

describe('Settings > Account > failures', () => {
  beforeEach(() => showToast.mockClear());

  it('says so when a word could not be saved', async () => {
    getCustomVocabulary.mockResolvedValueOnce(['alpha']);
    updateCustomVocabulary.mockRejectedValueOnce(new Error('offline'));
    render(<SettingsPage />);

    await addWord('omi');

    await waitFor(() =>
      expect(showToast).toHaveBeenCalledWith(
        'Failed to save setting. Please try again.',
        'error',
      ),
    );
  });

  it('says so when the account could not be deleted', async () => {
    deleteAccount.mockRejectedValueOnce(new Error('offline'));
    render(<SettingsPage />);

    fireEvent.click(await screen.findByRole('button', { name: /Delete Account/ }));
    await screen.findByText(/This action cannot be undone/);
    fireEvent.click(screen.getAllByRole('button', { name: 'Delete Account' }).at(-1)!);

    await waitFor(() =>
      expect(showToast).toHaveBeenCalledWith(
        'Failed to delete account. Please try again.',
        'error',
      ),
    );
  });
});
