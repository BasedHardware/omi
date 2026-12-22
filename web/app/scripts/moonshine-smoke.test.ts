import { describe, expect, test } from 'bun:test';
import { renderToStaticMarkup } from 'react-dom/server';
import { GET as searchApps } from '../src/app/api/apps/search/route';
import { GET as proxy } from '../src/app/api/proxy/[...path]/route';
import { GET as root } from '../src/app/route';
import { GET as robots } from '../src/app/robots.txt/route';
import {
  BUN_REQUEST_TIMEOUT_SECONDS,
  buildPublicEnvironment,
  deriveWebSocketBaseUrl,
} from './copy-moonshine-assets';
import { marketplaceLinks } from './marketplace-metadata';

describe('Moonshine web routes', () => {
  test('keeps the public login redirect relative behind TLS termination', () => {
    const response = root(new Request('http://internal:8080/?source=test'));
    expect(response.status).toBe(302);
    expect(response.headers.get('location')).toBe('/login');
  });

  test('returns an empty result for a blank app search', async () => {
    const response = await searchApps(new Request('http://localhost/api/apps/search?q='));
    expect(response.status).toBe(200);
    expect(await response.json()).toEqual({ results: [], count: 0, query: '' });
  });

  test('fails closed when the API proxy has no auth header', async () => {
    const response = await proxy(new Request('http://localhost/api/proxy/v1/health'));
    expect(response.status).toBe(401);
    expect(await response.json()).toEqual({ error: 'Authorization header required' });
  });

  test('serves robots policy through a Moonshine route handler', async () => {
    const response = await robots();
    expect(response.headers.get('content-type')).toContain('text/plain');
    expect(await response.text()).toContain('Sitemap: https://omi.me/sitemap.xml');
  });

  test('renders a ready public-build canary without waiting for hydration', async () => {
    const names = [
      'NEXT_PUBLIC_API_BASE_URL',
      'NEXT_PUBLIC_FIREBASE_API_KEY',
      'NEXT_PUBLIC_FIREBASE_AUTH_DOMAIN',
      'NEXT_PUBLIC_FIREBASE_PROJECT_ID',
      'NEXT_PUBLIC_FIREBASE_STORAGE_BUCKET',
      'NEXT_PUBLIC_FIREBASE_MESSAGING_SENDER_ID',
      'NEXT_PUBLIC_FIREBASE_APP_ID',
      'NEXT_PUBLIC_FIREBASE_MEASUREMENT_ID',
      'NEXT_PUBLIC_FIREBASE_VAPID_KEY',
    ];
    const previous = new Map(names.map((name) => [name, process.env[name]]));
    try {
      for (const name of names) process.env[name] = 'test-value';
      const { PublicBuildCanary } = await import('../src/components/public-build-canary');
      expect(renderToStaticMarkup(PublicBuildCanary())).toContain(
        'data-omi-public-build-canary="app:ready"',
      );
    } finally {
      for (const [name, value] of previous) {
        if (value === undefined) delete process.env[name];
        else process.env[name] = value;
      }
    }
  });

  test('arms the bun request timeout before the handler can block on the upstream', async () => {
    expect(BUN_REQUEST_TIMEOUT_SECONDS).toBeGreaterThan(10);
    expect(BUN_REQUEST_TIMEOUT_SECONDS).toBeLessThanOrEqual(255);
    const source = await Bun.file(
      new URL('./copy-moonshine-assets.ts', import.meta.url),
    ).text();
    const fetchStart = source.indexOf('const fetch = async (request) => {');
    const armed = source.indexOf(
      'server.timeout(request, ${BUN_REQUEST_TIMEOUT_SECONDS});',
      fetchStart,
    );
    const handlerAwait = source.indexOf(
      'const response = await handler(request);',
      fetchStart,
    );
    expect(fetchStart).toBeGreaterThan(-1);
    expect(armed).toBeGreaterThan(fetchStart);
    expect(handlerAwait).toBeGreaterThan(armed);
  });

  test('derives recording WebSockets from the selected API environment', () => {
    expect(deriveWebSocketBaseUrl('https://api.omiapi.com')).toBe('wss://api.omiapi.com');
    expect(deriveWebSocketBaseUrl('http://localhost:8000')).toBe('ws://localhost:8000');
    expect(
      buildPublicEnvironment({
        NEXT_PUBLIC_API_BASE_URL: 'https://api.omiapi.com',
      }).NEXT_PUBLIC_WS_BASE_URL,
    ).toBe('wss://api.omiapi.com');
    expect(
      buildPublicEnvironment({
        NEXT_PUBLIC_API_BASE_URL: 'https://api.omiapi.com',
        NEXT_PUBLIC_WS_BASE_URL: 'wss://recording.example.com',
      }).NEXT_PUBLIC_WS_BASE_URL,
    ).toBe('wss://recording.example.com');
  });
});

describe('Marketplace previews', () => {
  test('publishes HTTPS links and an available image on both public hosts', async () => {
    for (const host of ['app.omi.me', 'home.omi.me']) {
      const request = new URL('http://' + host + '/apps?source=share');
      expect(marketplaceLinks(request, '/apps', '/og-apps.png')).toEqual({
        canonical: 'https://' + host + '/apps',
        image: 'https://' + host + '/og-apps.png',
      });
    }
    const image = Bun.file(new URL('../public/og-apps.png', import.meta.url));
    expect(await image.exists()).toBe(true);
  });

  test('preserves local origins, external images and absent metadata', () => {
    const url = new URL('http://localhost:3000/apps/example');
    expect(marketplaceLinks(url, url.pathname, 'https://cdn.example/icon.png')).toEqual({
      canonical: 'http://localhost:3000/apps/example',
      image: 'https://cdn.example/icon.png',
    });
    expect(marketplaceLinks(url)).toEqual({ canonical: undefined, image: undefined });
  });
});
