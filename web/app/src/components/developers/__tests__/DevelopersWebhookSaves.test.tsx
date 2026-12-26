import { act, fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const server = vi.hoisted(() => ({
  webhooks: {} as Record<string, { url: string; enabled: boolean }>,
  // Requests that have not reached the server yet
  waiting: [] as { type: string; arrive: () => void; fail: () => void }[],
}));

const showToast = vi.hoisted(() => vi.fn());
vi.mock('@/components/ui/Toast', () => ({ useToast: () => ({ showToast }) }));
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
    setDeveloperWebhookUrlOnly: (type: string, url: string) => send(type, { url }),
    enableDeveloperWebhook: (type: string) => send(type, { enabled: true }),
    disableDeveloperWebhook: (type: string) => send(type, { enabled: false }),
  };
});

import { clearAllCache } from '@/lib/cache';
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
    showToast.mockClear();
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

  describe('when a field is left while Off is being saved', () => {
    const cases = [
      {
        name: 'address',
        type: 'memory_created',
        off: /conversation events webhook/i,
        from: 'https://a.test/old',
        to: 'https://a.test/new',
        saved: 'https://a.test/new',
      },
      {
        name: 'delay',
        type: 'audio_bytes',
        off: /audio bytes webhook/i,
        from: '30',
        to: '45',
        saved: 'https://c.test/old,45',
      },
    ];

    async function offThenEdit({ off, from, to }: (typeof cases)[number]) {
      await act(async () => {
        fireEvent.click(toggle(off));
      });
      const input = field(from);
      edit(input, to);
      await act(async () => {
        fireEvent.blur(input);
      });
    }

    it.each(cases)('stays off after the $name was edited', async (field) => {
      await offThenEdit(field);
      while (server.waiting.length) {
        await act(async () => server.waiting.shift()!.arrive());
        // Not even for a moment
        expect(server.webhooks[field.type].enabled).toBe(false);
      }

      expect(server.webhooks[field.type]).toEqual({ url: field.saved, enabled: false });
      expect(toggle(field.off)).toHaveAttribute('aria-pressed', 'false');
    });

    it.each(cases)('shows it on, and says so, when Off fails ($name)', async (field) => {
      await offThenEdit(field);
      await act(async () => server.waiting.shift()!.fail());
      await arriveAll();

      expect(showToast).toHaveBeenCalledExactlyOnceWith(
        'Failed to update webhook. Please try again.',
        'error',
      );
      expect(toggle(field.off)).toHaveAttribute('aria-pressed', 'true');
      expect(server.webhooks[field.type]).toEqual({ url: field.saved, enabled: true });
    });

    it('stays off when the first of two Offs fails', async () => {
      const [address] = cases;
      await act(async () => {
        fireEvent.click(toggle(address.off));
      });
      await offThenEdit(address);
      await act(async () => server.waiting.shift()!.fail());
      await arriveAll();
      expect(server.webhooks.memory_created.enabled).toBe(false);
      expect(toggle(address.off)).toHaveAttribute('aria-pressed', 'false');
    });

    it('can be turned on again afterwards', async () => {
      const [address] = cases;
      await offThenEdit(address);
      await arriveAll();
      await act(async () => {
        fireEvent.click(toggle(address.off));
      });
      await arriveAll();
      const input = field(address.to);
      await act(async () => {
        fireEvent.blur(input);
      });
      await arriveAll();
      expect(server.webhooks.memory_created).toEqual({ url: address.to, enabled: true });
    });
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

  it('drops a save that still waits when the sign-in ends', async () => {
    const input = field('https://a.test/old');
    edit(input, 'https://a.test/new');
    await act(async () => {
      fireEvent.blur(input);
      fireEvent.click(toggle(/conversation events webhook/i));
    });
    expect(server.waiting).toHaveLength(1);
    clearAllCache();
    await arriveAll();
    expect(server.webhooks.memory_created.enabled).toBe(true);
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
