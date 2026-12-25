import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

vi.mock('@/components/marketplace/plugin-card/CompactPluginCard', () => ({
  CompactPluginCard: ({ plugin }: { plugin: { name: string } }) => <p>{plugin.name}</p>,
}));

import { SearchBar } from '@/components/marketplace/SearchBar';

const answers = new Map<string, () => void>();

beforeEach(() => {
  vi.useFakeTimers();
  answers.clear();
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      const query = new URL(url, 'http://localhost').searchParams.get('q')!;
      return new Promise((resolve) => {
        answers.set(query, () =>
          resolve({
            ok: true,
            json: async () => ({ results: [{ id: query, name: `App for ${query}` }] }),
          }),
        );
      });
    }),
  );
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

async function type(value: string) {
  fireEvent.change(screen.getByRole('textbox'), { target: { value } });
  await act(async () => vi.advanceTimersByTime(200));
}

it('keeps the results of the last search when an earlier one answers later', async () => {
  render(<SearchBar />);
  await type('no');
  await type('notes');

  await act(async () => answers.get('notes')!());
  expect(screen.getByText('App for notes')).toBeInTheDocument();
  await act(async () => answers.get('no')!());
  expect(screen.getByText('App for notes')).toBeInTheDocument();
  expect(screen.queryByText('App for no')).not.toBeInTheDocument();
});

it('stays cleared when it is cleared right after typing', async () => {
  render(<SearchBar />);
  fireEvent.change(screen.getByRole('textbox'), { target: { value: 'notes' } });
  fireEvent.click(screen.getByRole('button'));
  await act(async () => vi.advanceTimersByTime(200));
  expect(screen.getByRole('textbox')).toHaveValue('');
  expect(fetch).not.toHaveBeenCalled();
});
