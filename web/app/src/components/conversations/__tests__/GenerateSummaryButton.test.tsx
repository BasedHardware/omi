import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

const api = vi.hoisted(() => ({
  getApp: vi.fn(),
  reprocessConversation: vi.fn(),
  testConversationPrompt: vi.fn(),
  createApp: vi.fn(async () => ({ app_id: 'template-1' })),
  enableApp: vi.fn(async () => {}),
  generateAppDescriptionAndEmoji: vi.fn(async () => ({ description: 'd', emoji: 'x' })),
  getInstalledApps: vi.fn(async () => ({ data: [] })),
}));
vi.mock('@/lib/api', () => api);
vi.mock('@/lib/firebase', () => ({ auth: { currentUser: { uid: 'user-1' } } }));

import { GenerateSummaryButton } from '../GenerateSummaryButton';

beforeEach(() => {
  vi.clearAllMocks();
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    fillRect: vi.fn(),
    fillText: vi.fn(),
  } as never);
  vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation((done) =>
    done(new Blob(['icon'])),
  );
});
afterEach(() => vi.restoreAllMocks());

async function createTemplate() {
  render(
    <GenerateSummaryButton
      conversationId="c1"
      suggestedAppIds={[]}
      existingAppResults={[]}
      onGenerateComplete={vi.fn()}
    />,
  );
  fireEvent.click(screen.getByRole('button', { name: 'Templates' }));
  fireEvent.click(await screen.findByRole('button', { name: /Create Custom Template/ }));
  const [name, prompt] = screen.getAllByRole('textbox');
  fireEvent.change(name, { target: { value: 'Weekly notes' } });
  fireEvent.change(prompt, { target: { value: 'Summarise the decisions' } });
  fireEvent.click(screen.getByRole('button', { name: /^Create/ }));
}

it('does not say the template failed when only its first summary did', async () => {
  api.reprocessConversation.mockRejectedValueOnce(new Error('offline'));
  await createTemplate();

  expect(
    await screen.findByText(/Template created, but the summary failed/),
  ).toBeVisible();
  expect(screen.queryByText(/Failed to create template/)).toBeNull();
  expect(api.createApp).toHaveBeenCalledOnce();
});

it('shows that the first summary is being generated', async () => {
  const pending = Promise.withResolvers<unknown>();
  api.reprocessConversation.mockReturnValueOnce(pending.promise);
  await createTemplate();

  expect(await screen.findByText('Generating...')).toBeVisible();
  pending.resolve({ id: 'c1' });
  await waitFor(() => expect(screen.getByText('Templates')).toBeVisible());
});
