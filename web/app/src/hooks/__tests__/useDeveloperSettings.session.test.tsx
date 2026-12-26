import { act, renderHook, screen } from '@testing-library/react';
import { expect, it, vi } from 'vitest';
import { ToastProvider } from '@/components/ui/Toast';
import { useDeveloperSettings } from '@/hooks/useDeveloperSettings';
import { deleteDeveloperApiKey } from '@/lib/api';
import { setCacheOwner } from '@/lib/cache';

vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  getDeveloperApiKeys: vi.fn(async () => []),
  getMcpApiKeys: vi.fn(async () => []),
  getDeveloperWebhooksStatus: vi.fn(async () => ({})),
  getDeveloperWebhook: vi.fn(async () => ({ url: '' })),
  deleteDeveloperApiKey: vi.fn(),
}));

const failed = 'Failed to delete API key. Please try again.';

it('reports a failed write only within its sign-in', async () => {
  vi.spyOn(console, 'error').mockImplementation(() => {});
  setCacheOwner('first');
  const { result } = renderHook(() => useDeveloperSettings(), { wrapper: ToastProvider });
  let fail = (_error: Error) => {};
  vi.mocked(deleteDeveloperApiKey).mockImplementation(
    () => new Promise((_, reject) => (fail = reject)),
  );

  let deleted = result.current.handleDeleteApiKey('key');
  setCacheOwner('second');
  await act(async () => {
    fail(new Error('late'));
    await deleted;
  });
  expect(screen.queryByText(failed)).toBeNull();

  setCacheOwner('first');
  const again = renderHook(() => useDeveloperSettings(), { wrapper: ToastProvider });
  deleted = again.result.current.handleDeleteApiKey('key');
  await act(async () => {
    fail(new Error('refused'));
    await deleted;
  });
  expect(screen.getByText(failed)).toBeInTheDocument();
});
