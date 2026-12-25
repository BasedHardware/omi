import { beforeEach, describe, expect, it, vi } from 'vitest';

type CacheModule = typeof import('../cache');

let cache: CacheModule;

/** A page load: module state starts over, sessionStorage and localStorage stay. */
async function loadPage(): Promise<void> {
  vi.resetModules();
  cache = await import('../cache');
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => (resolve = done));
  return { promise, resolve };
}

beforeEach(async () => {
  vi.useFakeTimers();
  sessionStorage.clear();
  localStorage.clear();
  await loadPage();
});

describe('cache owner', () => {
  it('starts empty for every sign-in', () => {
    cache.setCacheOwner('first');
    cache.setCache('conversations:all:::', ['row']);
    vi.runAllTimers();
    expect(sessionStorage.getItem('omi_cache')).toContain('row');

    cache.setCacheOwner(null);
    expect(cache.getCache('conversations:all:::')).toBeNull();
    expect(sessionStorage.getItem('omi_cache')).toBeNull();

    cache.setCacheOwner('second');
    expect(cache.getCache('conversations:all:::')).toBeNull();
  });

  it('cancels the delayed storage write when the sign-in changes', () => {
    cache.setCacheOwner('first');
    cache.setCache('folders', ['row']);
    cache.setCacheOwner('second'); // before the delayed write to sessionStorage
    vi.runAllTimers();
    expect(cache.getCache('folders')).toBeNull();
    expect(sessionStorage.getItem('omi_cache')).toBeNull();
  });

  it('keeps the cache while the same account stays signed in', () => {
    cache.setCacheOwner('first');
    cache.setCache('folders', ['row']);
    cache.setCacheOwner('first');
    expect(cache.getCache('folders')?.data).toEqual(['row']);
  });

  it('stores a request only within its sign-in', async () => {
    cache.setCacheOwner('first');
    const late = deferred<string>();
    const read = cache.fetchWithCache('conversation:1', () => late.promise);
    cache.setCacheOwner('second');
    late.resolve('late');
    await read;
    vi.runAllTimers();
    expect(cache.getCache('conversation:1')).toBeNull();
    expect(sessionStorage.getItem('omi_cache')).toBeNull();
  });

  it('stores a background refresh only within its sign-in', async () => {
    cache.setCacheOwner('first');
    cache.setCache('conversation:1', 'old', -1);
    const late = deferred<string>();
    await cache.fetchWithCache('conversation:1', () => late.promise, {
      onStaleData: () => {},
    });
    cache.setCacheOwner('second');
    late.resolve('late');
    await vi.runAllTimersAsync();
    expect(cache.getCache('conversation:1')).toBeNull();
  });

  it('shares requests only within one sign-in', async () => {
    cache.setCacheOwner('first');
    const first = deferred<string>();
    const old = cache.deduplicatedFetch('open:1', () => first.promise);
    cache.setCacheOwner('second');
    expect(cache.pendingFetch('open:1')).toBeUndefined();

    const second = deferred<string>();
    const current = cache.deduplicatedFetch('open:1', () => second.promise);
    first.resolve('first');
    await old;
    // The old request ending must not unregister the new one
    expect(cache.pendingFetch('open:1')).toBeDefined();
    second.resolve('second');
    expect(await current).toBe('second');
  });

  it('restores the stored copy for the account that wrote it', async () => {
    cache.setCacheOwner('first');
    cache.setCache('folders', ['row']);
    vi.runAllTimers();

    await loadPage();
    expect(cache.getCache('folders')).toBeNull(); // nobody is known yet
    cache.setCacheOwner('first');
    expect(cache.getCache('folders')?.data).toEqual(['row']);

    await loadPage();
    cache.setCacheOwner('second');
    expect(cache.getCache('folders')).toBeNull();
    expect(sessionStorage.getItem('omi_cache')).toBeNull();
  });

  it('drops a stored copy that names no account', () => {
    sessionStorage.setItem(
      'omi_cache',
      JSON.stringify({ folders: { data: ['row'], timestamp: Date.now(), ttl: 60_000 } }),
    );
    cache.setCacheOwner('first');
    expect(cache.getCache('folders')).toBeNull();
    expect(sessionStorage.getItem('omi_cache')).toBeNull();
  });
});

describe('stored copy that cannot be read', () => {
  it('is removed', () => {
    sessionStorage.setItem('omi_cache', '{');
    cache.setCacheOwner('first');
    expect(sessionStorage.length).toBe(0);
  });
});

describe('notification history', () => {
  const row = { id: 'n1', title: 'T', body: 'B' } as never;

  it('is read back by the account that saved it', async () => {
    const storage = await import('../notificationStorage');
    cache.setCacheOwner('first');
    storage.saveNotifications([row]);
    expect(storage.loadNotifications()).toHaveLength(1);

    cache.setCacheOwner('second');
    expect(storage.loadNotifications()).toEqual([]);
    storage.dropOtherNotifications('second');
    expect(localStorage.length).toBe(0);
  });

  it('keeps what another tab already saved for the account signing in', async () => {
    const storage = await import('../notificationStorage');
    cache.setCacheOwner('second');
    storage.saveNotifications([row]);
    storage.dropOtherNotifications('second');
    expect(storage.loadNotifications()).toHaveLength(1);
  });

  it('drops a history that names no account', async () => {
    localStorage.setItem('omi-notifications', JSON.stringify([row]));
    const storage = await import('../notificationStorage');
    cache.setCacheOwner('first');
    expect(storage.loadNotifications()).toEqual([]);
    storage.dropOtherNotifications('first');
    expect(localStorage.length).toBe(0);
  });
});
