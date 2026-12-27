import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@tschk/moonshine-next/link', () => ({
  default: ({ children }: { children: React.ReactNode }) => <a>{children}</a>,
}));
vi.mock('@/components/marketplace/plugin-card/CompactPluginCard', () => ({
  CompactPluginCard: ({ plugin }: { plugin: { name: string } }) => <p>{plugin.name}</p>,
}));
vi.mock('@/components/marketplace/ScrollableCategoryNav', () => ({
  ScrollableCategoryNav: () => null,
}));

import AppList from '@/components/marketplace/AppList';

type Search = { query: string; answer: () => void; fail: () => void };
let searches: Search[] = [];

beforeEach(() => {
  vi.useFakeTimers();
  vi.spyOn(console, 'error').mockImplementation(() => {});
  searches = [];
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      const query = new URL(url, 'http://localhost').searchParams.get('q')!;
      return new Promise((resolve) => {
        const results = [{ id: query, name: `App for ${query}` }];
        searches.push({
          query,
          answer: () => resolve({ ok: true, json: async () => ({ results }) }),
          fail: () => resolve({ ok: false, status: 503 }),
        });
      });
    }),
  );
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const type = (value: string) =>
  fireEvent.change(screen.getByRole('textbox'), { target: { value } });
const pause = () => act(async () => vi.advanceTimersByTime(200));
const settle = (search: Search, how: 'answer' | 'fail' = 'answer') =>
  act(async () => search[how]());
const store = () => screen.queryByText('Featured Applications');

describe('App store search', () => {
  beforeEach(() => void render(<AppList initialPlugins={[]} initialStats={[]} />));

  it('drops the old results as soon as the text changes', async () => {
    type('notes');
    await pause();
    await settle(searches[0]);
    expect(screen.getByText('App for notes')).toBeInTheDocument();

    type('music');
    expect(screen.queryByText('App for notes')).not.toBeInTheDocument();
    expect(screen.queryByText(/Search Results/)).not.toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Searching');
    await pause();
    await settle(searches[1]);
    expect(screen.getByText('App for music')).toBeInTheDocument();
  });

  it('drops the old error as soon as the text changes', async () => {
    type('notes');
    await pause();
    await settle(searches[0], 'fail');
    expect(screen.getByRole('alert')).toBeInTheDocument();

    type('music');
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('ignores an earlier search that answers later', async () => {
    type('no');
    await pause();
    type('notes');
    await settle(searches[0]);
    expect(screen.queryByText('App for no')).not.toBeInTheDocument();
    await pause();
    await settle(searches[1]);
    expect(screen.getByText('App for notes')).toBeInTheDocument();
  });

  it('keeps the newest answer when the same text is searched twice', async () => {
    for (const text of ['no', 'notes', 'no']) {
      type(text);
      await pause();
    }
    expect(searches.map((search) => search.query)).toEqual(['no', 'notes', 'no']);
    await settle(searches[2]);
    await settle(searches[0], 'fail');
    expect(screen.getByText('App for no')).toBeInTheDocument();
    expect(screen.queryByRole('alert')).not.toBeInTheDocument();
  });

  it('keeps the results when only a space is added', async () => {
    type('notes');
    await pause();
    await settle(searches[0]);
    type('notes ');
    await pause();
    expect(screen.getByText('App for notes')).toBeInTheDocument();
    expect(searches).toHaveLength(1);
  });

  it('shows the store again at once when the box is emptied by hand', async () => {
    type('notes');
    await pause();
    await settle(searches[0]);
    expect(store()).not.toBeInTheDocument();
    type('');
    expect(screen.queryByText('App for notes')).not.toBeInTheDocument();
    expect(store()).toBeInTheDocument();
  });

  it('stays cleared when it is cleared right after typing', async () => {
    type('notes');
    fireEvent.click(screen.getByRole('textbox').parentElement!.querySelector('button')!);
    await pause();
    expect(screen.getByRole('textbox')).toHaveValue('');
    expect(searches).toHaveLength(0);
    expect(store()).toBeInTheDocument();
  });
});
