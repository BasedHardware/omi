import { act, renderHook, waitFor } from '@testing-library/react';
import { expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({ enableDeveloperWebhook: vi.fn() }));
vi.mock('@/components/ui/Toast', () => ({ useToast: () => ({ showToast: vi.fn() }) }));
vi.mock('@/lib/api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/api')>()),
  getDeveloperApiKeys: vi.fn(async () => []),
  getMcpApiKeys: vi.fn(async () => []),
  getDeveloperWebhook: vi.fn(async () => ({ url: 'https://hooks.test/omi' })),
  getDeveloperWebhooksStatus: vi.fn(async () => ({})),
  setDeveloperWebhook: vi.fn(async () => {}),
  enableDeveloperWebhook: api.enableDeveloperWebhook,
}));

import { useDeveloperSettings } from '@/hooks/useDeveloperSettings';

it('keeps both webhooks on when they are switched on one right after the other', async () => {
  const answers: (() => void)[] = [];
  api.enableDeveloperWebhook.mockImplementation(
    () => new Promise<void>((resolve) => answers.push(resolve)),
  );
  const { result } = renderHook(() => useDeveloperSettings());
  await waitFor(() => expect(result.current.isLoading).toBe(false));

  await act(async () => {
    void result.current.handleWebhookChange('memory_created', true);
    void result.current.handleWebhookChange('day_summary', true);
  });
  await act(async () => answers.forEach((answer) => answer()));

  expect(result.current.webhooks.memory_created).toEqual({
    enabled: true,
    url: 'https://hooks.test/omi',
  });
  expect(result.current.webhooks.day_summary?.enabled).toBe(true);
});
