/**
 * Shared caching infrastructure for API data
 *
 * Features:
 * - Typed cache entries by domain (conversations, memories, etc.)
 * - Stale-while-revalidate support
 * - Event-based cache invalidation
 * - Request deduplication
 */

// Cache TTL constants
export const CACHE_TTL = {
  SHORT: 60 * 1000, // 1 minute - user-specific frequently changing data
  MEDIUM: 5 * 60 * 1000, // 5 minutes - lists that update occasionally
  LONG: 60 * 60 * 1000, // 1 hour - static/reference data
} as const;

// Cache entry with metadata
interface CacheEntry<T> {
  data: T;
  timestamp: number;
  ttl: number;
}

/** Scope for data that is both user-owned and backend-environment-specific. */
export interface MemoryCacheScope {
  ownerId: string;
  backendScope: string;
}

export function getMemoryBackendScope(): string {
  const configured =
    typeof process !== 'undefined' ? process.env.NEXT_PUBLIC_API_BASE_URL : undefined;
  if (configured) return configured.replace(/\/$/, '');
  if (typeof window !== 'undefined') return window.location.origin;
  return 'unknown';
}

export function memoryCacheScopeKey(scope: MemoryCacheScope): string {
  return `owner=${encodeURIComponent(scope.ownerId)}&backend=${encodeURIComponent(
    scope.backendScope,
  )}`;
}

// In-flight request tracking for deduplication
const pendingRequests = new Map<string, Promise<unknown>>();

export function pendingFetch<T>(key: string): Promise<T> | undefined {
  return pendingRequests.get(key) as Promise<T> | undefined;
}

// Main cache storage
const cache = new Map<string, CacheEntry<unknown>>();

// Keys that should persist to sessionStorage for instant loads
const PERSISTENT_KEYS = ['memories:', 'conversations:', 'actionItems', 'folders'];

interface StoredCache {
  owner: string;
  entries: Record<string, CacheEntry<unknown>>;
}

// The signed-in account the cache belongs to; undefined until auth first answers.
let cacheOwner: string | null | undefined;
let cacheEpoch = 0;
const clearListeners = new Set<() => void>();

/**
 * Bind the cache to the signed-in account. The auth provider calls this on every
 * auth change, before anything renders for the new account.
 */
export function setCacheOwner(ownerId: string | null): void {
  if (ownerId === cacheOwner) return;
  if (cacheOwner) clearAllCache();
  cacheOwner = ownerId;
  restoreCache();
}

export function getCacheOwner(): string | null {
  return cacheOwner ?? null;
}

/**
 * Capture the current sign-in before async work. The returned check is false once
 * that sign-in has ended, and what the work produced must then not be stored.
 */
export function cacheSession(): () => boolean {
  const epoch = cacheEpoch;
  return () => epoch === cacheEpoch;
}

/** For module-level copies of account data kept outside this cache. */
export function onCacheClear(listener: () => void): () => void {
  clearListeners.add(listener);
  return () => clearListeners.delete(listener);
}

function removeStoredCache(): void {
  if (typeof window === 'undefined') return;
  try {
    sessionStorage.removeItem('omi_cache');
  } catch {
    // Ignore storage errors
  }
}

// Restore this account's entries from sessionStorage, or drop another account's.
function restoreCache(): void {
  if (typeof window === 'undefined') return;
  try {
    // A page reload starts from the server, not from the stored copy
    const navEntry = performance.getEntriesByType('navigation')[0] as
      | PerformanceNavigationTiming
      | undefined;
    const raw = sessionStorage.getItem('omi_cache');
    if (!raw) return;
    const stored = JSON.parse(raw) as Partial<StoredCache>;
    if (navEntry?.type === 'reload' || !cacheOwner || stored.owner !== cacheOwner) {
      sessionStorage.removeItem('omi_cache');
      return;
    }
    for (const [key, entry] of Object.entries(stored.entries ?? {})) {
      // Only restore if not expired (check against original TTL)
      if (!cache.has(key) && Date.now() - entry.timestamp < entry.ttl) {
        cache.set(key, entry);
      }
    }
  } catch {
    // Unreadable or unavailable storage: start empty
    removeStoredCache();
  }
}

// Persist cache to sessionStorage (debounced)
let persistTimeout: ReturnType<typeof setTimeout> | null = null;
function persistCache(): void {
  if (typeof window === 'undefined' || !cacheOwner) return;
  if (persistTimeout) clearTimeout(persistTimeout);
  const owner = cacheOwner;

  persistTimeout = setTimeout(() => {
    try {
      const entries: StoredCache['entries'] = {};
      for (const [key, entry] of cache.entries()) {
        // Only persist certain keys to avoid bloating storage
        if (PERSISTENT_KEYS.some((pattern) => key.includes(pattern))) {
          entries[key] = entry;
        }
      }
      const stored: StoredCache = { owner, entries };
      sessionStorage.setItem('omi_cache', JSON.stringify(stored));
    } catch {
      // Ignore storage errors (quota exceeded, etc.)
    }
  }, 100); // Debounce 100ms
}

// Event listeners for invalidation
type InvalidationListener = (pattern: string) => void;
const invalidationListeners = new Set<InvalidationListener>();

/**
 * Get cached data
 * @returns { data, isStale } or null if not in cache
 */
export function getCache<T>(key: string): { data: T; isStale: boolean } | null {
  const entry = cache.get(key) as CacheEntry<T> | undefined;
  if (!entry) return null;

  const isStale = Date.now() - entry.timestamp > entry.ttl;
  return { data: entry.data, isStale };
}

/**
 * Set cache data
 */
export function setCache<T>(key: string, data: T, ttl: number = CACHE_TTL.MEDIUM): void {
  cache.set(key, { data, timestamp: Date.now(), ttl });
  persistCache();
}

/**
 * Update cache data in place (for optimistic updates)
 */
export function updateCache<T>(key: string, updater: (data: T) => T): void {
  const entry = cache.get(key) as CacheEntry<T> | undefined;
  if (entry) {
    entry.data = updater(entry.data);
    entry.timestamp = Date.now(); // Refresh timestamp on update
    persistCache();
  }
}

/**
 * Delete specific cache entry
 */
export function deleteCache(key: string): void {
  cache.delete(key);
  persistCache();
}

/** Delete entries for one data family without notifying active readers. */
export function deleteCachePattern(pattern: string, scope?: MemoryCacheScope): void {
  const scopeKey = scope ? memoryCacheScopeKey(scope) : null;
  for (const key of cache.keys()) {
    if (key.includes(pattern) && (!scopeKey || key.startsWith(`memories:${scopeKey}:`))) {
      cache.delete(key);
    }
  }
  persistCache();
}

/**
 * Invalidate cache entries matching a pattern
 * @param pattern - String pattern to match against cache keys
 */
export function invalidateCache(pattern: string): void {
  const keysToDelete: string[] = [];

  for (const key of cache.keys()) {
    if (key.includes(pattern)) {
      keysToDelete.push(key);
    }
  }

  keysToDelete.forEach((key) => cache.delete(key));
  persistCache();

  // Notify listeners
  invalidationListeners.forEach((listener) => listener(pattern));
}

/**
 * Invalidate a specific cache key (granular invalidation)
 * More efficient than pattern matching when you know the exact key
 * @param key - Exact cache key to invalidate
 */
export function invalidateCacheKey(key: string): void {
  if (cache.has(key)) {
    cache.delete(key);
    persistCache();
  }
}

/**
 * Invalidate multiple specific cache keys (batch granular invalidation)
 * @param keys - Array of exact cache keys to invalidate
 */
export function invalidateCacheKeys(keys: string[]): void {
  let deleted = false;
  for (const key of keys) {
    if (cache.has(key)) {
      cache.delete(key);
      deleted = true;
    }
  }
  if (deleted) {
    persistCache();
  }
}

/**
 * Subscribe to cache invalidation events
 * @returns Unsubscribe function
 */
export function onCacheInvalidation(listener: InvalidationListener): () => void {
  invalidationListeners.add(listener);
  return () => invalidationListeners.delete(listener);
}

/**
 * Deduplicated fetch - prevents multiple identical requests
 * If a request with the same key is already in flight, returns the existing promise
 */
export async function deduplicatedFetch<T>(
  key: string,
  fetcher: () => Promise<T>,
): Promise<T> {
  // Check if request is already in flight
  const pending = pendingRequests.get(key);
  if (pending) {
    return pending as Promise<T>;
  }

  // Start new request
  const promise = fetcher().finally(() => {
    if (pendingRequests.get(key) === promise) pendingRequests.delete(key);
  });

  pendingRequests.set(key, promise);
  return promise;
}

/**
 * Fetch with cache - returns cached data immediately if available,
 * then optionally revalidates in background
 */
export async function fetchWithCache<T>(
  key: string,
  fetcher: () => Promise<T>,
  options: {
    ttl?: number;
    forceRefresh?: boolean;
    onStaleData?: (data: T) => void;
  } = {},
): Promise<T> {
  const { ttl = CACHE_TTL.MEDIUM, forceRefresh = false, onStaleData } = options;
  const isCurrent = cacheSession();

  // Check cache first
  if (!forceRefresh) {
    const cached = getCache<T>(key);
    if (cached) {
      if (!cached.isStale) {
        // Fresh data - return immediately
        return cached.data;
      } else if (onStaleData) {
        // Stale data - return immediately and revalidate in background
        onStaleData(cached.data);
        // Background revalidation
        deduplicatedFetch(key, fetcher)
          .then((freshData) => {
            if (isCurrent()) setCache(key, freshData, ttl);
          })
          .catch(console.error);
        return cached.data;
      }
    }
  }

  // Fetch fresh data
  const data = await deduplicatedFetch(key, fetcher);
  if (isCurrent()) setCache(key, data, ttl);
  return data;
}

/**
 * Clear everything cached for the account and end its session, so work still in
 * flight cannot store its result.
 */
export function clearAllCache(): void {
  cacheEpoch += 1;
  cache.clear();
  pendingRequests.clear();
  if (persistTimeout) clearTimeout(persistTimeout);
  persistTimeout = null;
  clearListeners.forEach((listener) => listener());
  removeStoredCache();
}

// Cache key generators for consistency
export const cacheKeys = {
  conversations: (
    folderId?: string,
    startDate?: string,
    endDate?: string,
    starred?: boolean,
  ) =>
    `conversations:${folderId || 'all'}:${startDate || ''}:${endDate || ''}:${
      starred ?? ''
    }`,

  conversation: (id: string) => `conversation:${id}`,

  memories: (categories: string[], scope?: MemoryCacheScope) =>
    `memories:${scope ? `${memoryCacheScopeKey(scope)}:` : ''}${
      categories.length === 0 ? 'all' : [...categories].sort().join(',')
    }`,

  memory: (id: string) => `memory:${id}`,

  recaps: (offset: number) => `recaps:${offset}`,

  actionItems: () => 'actionItems',

  folders: () => 'folders',

  knowledgeGraph: () => 'knowledgeGraph',

  search: (type: string, query: string) => `search:${type}:${query}`,

  apps: (tab: string, filters?: string) => `apps:${tab}:${filters || ''}`,

  goals: (includeEnded: boolean) => `goals:${includeEnded ? 'all' : 'active'}`,

  scores: (date?: string) => `scores:${date || 'today'}`,
};

// Invalidation patterns for mutations
export const invalidationPatterns = {
  conversations: 'conversations',
  memories: 'memories',
  actionItems: 'actionItems',
  folders: 'folders',
  apps: 'apps',
  goals: 'goals',
};
