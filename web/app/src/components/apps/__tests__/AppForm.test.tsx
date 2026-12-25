import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { AppForm } from '@/components/apps/AppForm';
import type { PersonaSources } from '@/lib/omiApi.generated';
import type { App } from '@/types/apps';

const api = vi.hoisted(() => ({
  getAppCategories: vi.fn(async () => [{ id: 'productivity', title: 'Productivity' }]),
  getAppCapabilities: vi.fn(async () => [{ id: 'chat', title: 'Chat' }]),
  getNotificationScopes: vi.fn(async () => []),
  getPersonaSources: vi.fn(async (): Promise<PersonaSources[]> => []),
  getPaymentPlans: vi.fn(async () => []),
  createApp: vi.fn(async () => ({ app_id: 'app-2' })),
  updateApp: vi.fn<typeof import('@/lib/api').updateApp>().mockResolvedValue(undefined),
  uploadAppThumbnail: vi.fn(async () => ({
    thumbnail_url: 'https://cdn.test/new.jpg',
    thumbnail_id: 'thumb-new',
  })),
  generateAppDescription: vi.fn(async () => ''),
  deleteApp: vi.fn(async () => {}),
}));

vi.mock('@/lib/api', () => api);
vi.mock('@tschk/moonshine-next/navigation', () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn(), back: vi.fn() }),
}));
vi.mock('@tschk/moonshine-next/image', () => ({
  default: (props: Record<string, unknown>) => <img {...props} alt="" />,
}));

const app = {
  id: 'app-1',
  name: 'My App',
  description: 'Does a thing',
  category: 'productivity',
  capabilities: ['chat'],
  chat_prompt: 'be helpful',
  private: false,
  thumbnails: ['thumb-old'],
  thumbnail_urls: ['https://cdn.test/old.jpg'],
} as unknown as App;

async function uploadScreenshot(container: HTMLElement) {
  await screen.findByText('Screenshots');
  const inputs = container.querySelectorAll('input[type="file"]');
  const screenshotInput = inputs[inputs.length - 1] as HTMLInputElement;
  fireEvent.change(screenshotInput, {
    target: { files: [new File(['x'], 'shot.png', { type: 'image/png' })] },
  });
  await waitFor(() => expect(api.uploadAppThumbnail).toHaveBeenCalled());
}

describe('AppForm screenshots', () => {
  beforeEach(() => {
    api.updateApp.mockClear();
    api.uploadAppThumbnail.mockClear();
    api.getPersonaSources.mockClear();
  });

  it('saves an uploaded screenshot with the app', async () => {
    const { container } = render(<AppForm mode="edit" app={app} />);

    await uploadScreenshot(container);
    expect(api.getPersonaSources).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Save Changes' }));

    await waitFor(() =>
      expect(api.updateApp).toHaveBeenCalledWith(
        'app-1',
        expect.objectContaining({ thumbnails: ['thumb-old', 'thumb-new'] }),
        undefined,
      ),
    );
  });
});

describe('AppForm saved fields', () => {
  beforeEach(() => api.updateApp.mockClear());

  async function save(edited: Partial<App>) {
    render(<AppForm mode="edit" app={{ ...app, ...edited }} />);
    fireEvent.click(await screen.findByRole('button', { name: 'Save Changes' }));
    await waitFor(() => expect(api.updateApp).toHaveBeenCalled());
    return api.updateApp.mock.calls[0][1];
  }

  it('loads the notification scopes and saves them where the server reads them', async () => {
    const saved = await save({
      capabilities: ['proactive_notification'],
      proactive_notification: { scopes: ['user_name'] },
      source_code_url: 'https://github.com/example/app',
    });
    expect(saved.proactive_notification).toEqual({ scopes: ['user_name'] });
    expect(saved).not.toHaveProperty('proactive_notification_scopes');
  });

  it('tells the server when a paid app becomes free', async () => {
    expect((await save({ is_paid: false })).is_paid).toBe(false);
  });

  it('keeps the integration settings this form does not show', async () => {
    const hidden = {
      auth_steps: [{ name: 'Sign in', url: 'https://app.test/login' }],
      setup_instructions_file_path: 'https://app.test/setup',
      actions: [{ action: 'create_conversation' }],
      chat_tools_manifest_url: 'https://app.test/tools.json',
    };
    const saved = await save({
      capabilities: ['external_integration'],
      source_code_url: 'https://github.com/example/app',
      external_integration: { ...hidden, webhook_url: 'https://app.test/hook' },
    });
    expect(saved.external_integration).toMatchObject({
      ...hidden,
      webhook_url: 'https://app.test/hook',
    });
  });
});

describe('AppForm persona prompt', () => {
  const persona = {
    ...app,
    capabilities: ['persona'],
    chat_prompt: undefined,
    persona_prompt: 'You are Ada.',
  } as unknown as App;

  const sources: PersonaSources = {
    id: persona.id,
    name: persona.name,
    private: false,
    private_sources: 'public_only',
    answered: true,
    rebuilding: false,
  };

  it('waits for the matching lock and saves a description without the prompt', async () => {
    const request = Promise.withResolvers<PersonaSources[]>();
    api.getPersonaSources.mockReturnValueOnce(request.promise);
    api.updateApp.mockClear();
    await act(async () => {
      render(<AppForm mode="edit" app={persona} />);
    });
    expect(screen.queryByDisplayValue('You are Ada.')).toBeNull();
    request.resolve([
      { ...sources, id: 'another' },
      { ...sources, prompt_locked: true },
    ]);
    await screen.findByText('Omi writes this prompt from public data.');
    expect(screen.getByRole('heading', { name: 'Persona Prompt' })).toBeTruthy();
    expect(screen.queryByPlaceholderText(/Define the personality/)).toBeNull();
    fireEvent.change(screen.getByDisplayValue(persona.description), {
      target: { value: 'An updated description' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Save Changes' }));
    await waitFor(() =>
      expect(api.updateApp).toHaveBeenCalledWith(
        persona.id,
        expect.objectContaining({ description: 'An updated description' }),
        undefined,
      ),
    );
    expect(api.updateApp.mock.calls[0][1]).not.toHaveProperty('persona_prompt');
  });

  const unanswered = {
    ...sources,
    private: true,
    private_sources: null,
    answered: false,
    prompt_locked: false,
  };

  function togglePublic() {
    const setting = screen.getByText('Make Public').parentElement!.parentElement!;
    fireEvent.click(within(setting).getByRole('button'));
  }

  it('keeps the draft while toggling Make Public and omits it when publishing', async () => {
    api.getPersonaSources.mockResolvedValueOnce([
      { ...unanswered, prompt_locked_if_public: true },
    ]);
    api.updateApp.mockClear();
    render(<AppForm mode="edit" app={{ ...persona, private: true }} />);
    fireEvent.change(await screen.findByDisplayValue('You are Ada.'), {
      target: { value: 'Be Ada.' },
    });

    togglePublic();
    expect(screen.getByText('Omi writes this prompt from public data.')).toBeTruthy();
    expect(screen.queryByPlaceholderText(/Define the personality/)).toBeNull();
    togglePublic();
    expect(screen.getByDisplayValue('Be Ada.')).toBeTruthy();

    togglePublic();
    fireEvent.click(screen.getByRole('button', { name: 'Save Changes' }));
    await waitFor(() => expect(api.updateApp).toHaveBeenCalled());
    const edit = api.updateApp.mock.calls[0][1];
    expect(edit.private).toBe(false);
    expect(edit).not.toHaveProperty('persona_prompt');
  });

  it('keeps the box on Make Public when the server omits the publication lock', async () => {
    api.getPersonaSources.mockResolvedValueOnce([unanswered]);
    render(<AppForm mode="edit" app={{ ...persona, private: true }} />);
    await screen.findByDisplayValue('You are Ada.');
    togglePublic();
    expect(screen.getByDisplayValue('You are Ada.')).toBeTruthy();
  });

  it('allows editing after a timeout and ignores a late lock', async () => {
    vi.useFakeTimers();
    try {
      const request = Promise.withResolvers<PersonaSources[]>();
      api.getPersonaSources.mockReturnValueOnce(request.promise);
      render(<AppForm mode="edit" app={persona} />);
      await act(() => vi.advanceTimersByTimeAsync(3000));
      expect(screen.getByDisplayValue('You are Ada.')).toBeTruthy();
      await act(async () => request.resolve([{ ...sources, prompt_locked: true }]));
      expect(screen.getByDisplayValue('You are Ada.')).toBeTruthy();
    } finally {
      vi.useRealTimers();
    }
  });

  async function save(edit?: string) {
    api.updateApp.mockClear();
    render(<AppForm mode="edit" app={persona} />);
    const prompt = await screen.findByDisplayValue('You are Ada.');
    if (edit !== undefined) fireEvent.change(prompt, { target: { value: edit } });
    fireEvent.click(screen.getByRole('button', { name: 'Save Changes' }));
    await waitFor(() => expect(api.updateApp).toHaveBeenCalled());
    return api.updateApp.mock.calls[0][1];
  }

  it('leaves out a prompt that was not edited', async () => {
    expect(await save()).not.toHaveProperty('persona_prompt');
  });

  it('ignores the publication lock for an already public persona', async () => {
    api.getPersonaSources.mockResolvedValueOnce([
      { ...unanswered, private: false, prompt_locked_if_public: true },
    ]);
    expect(await save('Be Ada.')).toHaveProperty('persona_prompt', 'Be Ada.');
  });

  it('sends an edited prompt when the owner can edit it', async () => {
    api.getPersonaSources.mockResolvedValueOnce([{ ...sources, prompt_locked: false }]);
    expect(await save('Be Ada.')).toHaveProperty('persona_prompt', 'Be Ada.');
  });

  it('sends an edited prompt when the sources call fails', async () => {
    api.getPersonaSources.mockRejectedValueOnce(new Error('404'));
    expect(await save('Be Ada.')).toHaveProperty('persona_prompt', 'Be Ada.');
  });

  it('sends an edited prompt when the server omits the lock', async () => {
    api.getPersonaSources.mockResolvedValueOnce([sources]);
    expect(await save('Be Ada.')).toHaveProperty('persona_prompt', 'Be Ada.');
  });

  it('sends an edited prompt when only another persona is locked', async () => {
    api.getPersonaSources.mockResolvedValueOnce([
      { ...sources, id: 'another', prompt_locked: true },
    ]);
    expect(await save('Be Ada.')).toHaveProperty('persona_prompt', 'Be Ada.');
  });
});
