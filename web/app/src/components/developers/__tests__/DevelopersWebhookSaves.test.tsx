import { act, fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const server = vi.hoisted(() => ({
  webhooks: {} as Record<string, { url: string; enabled: boolean }>,
  // Requests that have not reached the server yet
  waiting: [] as { type: string; arrive: () => void; fail: () => void }[],
}));

vi.mock('@/components/ui/Toast', () => ({ useToast: () => ({ showToast: vi.fn() }) }));
vi.mock('@/components/developers/AgentConnectSection', () => ({
  AgentConnectSection: () => null,
}));
vi.mock('@/lib/api', async (importOriginal) => {
  const send = (type: string, change: object) =>
    new Promise<void>((resolve, reject) =>
      server.waiting.push({
        type,
        arrive: () => {
          Object.assign(server.webhooks[type], change);
          resolve();
        },
        fail: () => reject(new Error('Not a valid address')),
      }),
    );
  return {
    ...(await importOriginal<typeof import('@/lib/api')>()),
    getDeveloperApiKeys: vi.fn(async () => []),
    getMcpApiKeys: vi.fn(async () => []),
    getDeveloperWebhook: vi.fn(async (type: string) => ({
      url: server.webhooks[type].url,
    })),
    getDeveloperWebhooksStatus: vi.fn(async () =>
      Object.fromEntries(
        Object.entries(server.webhooks).map(([type, { enabled }]) => [type, enabled]),
      ),
    ),
    // Saving an address turns the webhook on, as the server does
    setDeveloperWebhook: (type: string, url: string) =>
      send(type, { url, enabled: true }),
    enableDeveloperWebhook: (type: string) => send(type, { enabled: true }),
    disableDeveloperWebhook: (type: string) => send(type, { enabled: false }),
  };
});

import { DevelopersPage } from '@/components/developers/DevelopersPage';

vi.stubGlobal('localStorage', { getItem: () => null, setItem() {}, removeItem() {} });

/** Lets every request arrive; `newestFirst` is a server that reorders them. */
async function arriveAll(newestFirst = false) {
  while (server.waiting.length) {
    const next = newestFirst ? server.waiting.pop()! : server.waiting.shift()!;
    await act(async () => next.arrive());
  }
}

const toggle = (name: RegExp) => screen.getByRole('button', { name });
const field = (value: string) => screen.getByDisplayValue(value) as HTMLInputElement;
const edit = (input: HTMLInputElement, value: string) =>
  fireEvent.change(input, { target: { value } });

describe('Developers > saving webhooks', () => {
  beforeEach(async () => {
    server.waiting = [];
    server.webhooks = {
      memory_created: { url: 'https://a.test/old', enabled: true },
      realtime_transcript: { url: 'https://b.test/old', enabled: true },
      audio_bytes: { url: 'https://c.test/old,30', enabled: true },
      day_summary: { url: 'https://d.test/old', enabled: true },
    };
    vi.spyOn(console, 'error').mockImplementation(() => {});
    render(<DevelopersPage />);
    await screen.findByDisplayValue('https://a.test/old');
  });

  it('leaves a webhook off when its address was edited just before', async () => {
    const input = field('https://a.test/old');
    edit(input, 'https://a.test/new');
    await act(async () => {
      fireEvent.blur(input);
      fireEvent.click(toggle(/conversation events webhook/i));
    });
    await arriveAll(true);

    expect(server.webhooks.memory_created).toEqual({
      url: 'https://a.test/new',
      enabled: false,
    });
    expect(toggle(/conversation events webhook/i)).toHaveAttribute(
      'aria-pressed',
      'false',
    );
  });

  it('turns a webhook off although its new address was refused', async () => {
    const input = field('https://a.test/old');
    edit(input, 'https://a.test/bad');
    await act(async () => {
      fireEvent.blur(input);
      fireEvent.click(toggle(/conversation events webhook/i));
    });
    await act(async () => server.waiting.shift()!.fail());
    await arriveAll();

    expect(server.webhooks.memory_created).toEqual({
      url: 'https://a.test/old',
      enabled: false,
    });
  });

  it('keeps unsaved text in the other fields and text typed during the save', async () => {
    const first = field('https://a.test/old');
    edit(first, 'https://a.test/new');
    await act(async () => {
      fireEvent.blur(first);
    });
    edit(first, 'https://a.test/newer');
    edit(field('https://b.test/old'), 'https://b.test/typing');
    edit(field('30'), '45');
    await arriveAll();

    expect(field('https://a.test/newer')).toBeInTheDocument();
    expect(field('https://b.test/typing')).toBeInTheDocument();
    expect(field('45')).toBeInTheDocument();
  });

  it('does not hold up one webhook for another', async () => {
    await act(async () => {
      fireEvent.click(toggle(/conversation events webhook/i));
      fireEvent.click(toggle(/day summary webhook/i));
    });
    expect(server.waiting.map(({ type }) => type)).toEqual([
      'memory_created',
      'day_summary',
    ]);
    await arriveAll();
    expect(toggle(/conversation events webhook/i)).toHaveAttribute(
      'aria-pressed',
      'false',
    );
    expect(toggle(/day summary webhook/i)).toHaveAttribute('aria-pressed', 'false');
  });

  it('shows the saved address again when the field is emptied', async () => {
    const input = field('https://a.test/old');
    edit(input, '');
    await act(async () => {
      fireEvent.blur(input);
    });
    await arriveAll();
    expect(input).toHaveValue('https://a.test/old');
    expect(server.webhooks.memory_created.url).toBe('https://a.test/old');
  });
});
