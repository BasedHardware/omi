import { fireEvent, render } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/components/marketplace/AppList', () => ({
  default: ({
    initialPlugins,
  }: {
    initialPlugins: Array<{ id: string; name: string }>;
  }) => (
    <div>
      {initialPlugins.map((plugin) => (
        <span key={plugin.id}>{plugin.name}</span>
      ))}
    </div>
  ),
}));
vi.mock('@/components/marketplace/PromoCard', () => ({ PromoCard: () => null }));
vi.mock('@/components/seo/JsonLd', () => ({ CollectionPageJsonLd: () => null }));
vi.mock('@/moonshine/register-client-route', () => ({
  registerMoonshineRoute: () => {},
}));

import AppsMarketplacePage from '@/app/(public)/apps/page';

afterEach(() => vi.unstubAllGlobals());

function page(offset: number, names: string[], hasNext = false) {
  return Response.json({
    groups: [
      { data: [{ id: 'featured', name: 'Featured' }], pagination: { hasNext: false } },
      { data: names.map((name) => ({ id: name, name })), pagination: { hasNext } },
    ],
    meta: { offset, limit: 100 },
  });
}

describe('apps marketplace background loading', () => {
  it('pages all groups once per offset and keeps loaded apps on failure and retry', async () => {
    const fetchPage = vi
      .fn()
      .mockResolvedValueOnce(page(0, ['First'], true))
      .mockResolvedValueOnce(page(100, ['Second'], true))
      .mockResolvedValueOnce(new Response(null, { status: 502 }))
      .mockResolvedValueOnce(page(200, ['Last']));
    vi.stubGlobal('fetch', fetchPage);

    const view = render(<AppsMarketplacePage />);
    expect(await view.findByRole('alert')).toHaveTextContent('Some apps');
    expect(view.getByText('First')).toBeTruthy();
    expect(view.getByText('Second')).toBeTruthy();
    fireEvent.click(view.getByRole('button', { name: 'Retry' }));
    expect(await view.findByText('Last')).toBeTruthy();
    expect(view.queryByRole('alert')).toBeNull();
    expect(view.getAllByText('Featured')).toHaveLength(1);
    expect(view.getByText('First')).toBeTruthy();
    expect(fetchPage.mock.calls.map(([url]) => url)).toEqual(
      [0, 100, 200, 200].map(
        (offset) =>
          `/api/proxy/public/v2/apps?limit=100&offset=${offset}&include_reviews=true`,
      ),
    );
  });

  it('shows a retry instead of an empty catalog when the first page fails', async () => {
    const fetchPage = vi
      .fn()
      .mockResolvedValueOnce(new Response(null, { status: 502 }))
      .mockResolvedValueOnce(page(0, ['Recovered']));
    vi.stubGlobal('fetch', fetchPage);
    const view = render(<AppsMarketplacePage />);
    fireEvent.click(await view.findByRole('button', { name: 'Retry' }));
    expect(await view.findByText('Recovered')).toBeTruthy();
    expect(view.queryByRole('alert')).toBeNull();
    expect(fetchPage).toHaveBeenCalledTimes(2);
  });

  it('rejects an unexpected offset instead of repeating a page', async () => {
    const fetchPage = vi.fn().mockResolvedValueOnce(page(100, ['Unexpected'], true));
    vi.stubGlobal('fetch', fetchPage);
    const view = render(<AppsMarketplacePage />);
    expect(await view.findByRole('alert')).toBeTruthy();
    expect(view.queryByText('Unexpected')).toBeNull();
    expect(fetchPage).toHaveBeenCalledOnce();
  });
});
