/**
 * Public API module for marketplace
 * These endpoints don't require authentication
 */

// For public marketplace, use the configured API base URL or fallback to production
const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL || 'https://api.omi.me';

/**
 * Base URL for public reads.
 *
 * In a browser these pages run on the web origin, and the backend allows no
 * cross-origin callers by default (`CORS_ALLOWED_ORIGINS` is empty in
 * `backend/main.py`), so a direct call is blocked before it is sent. Go through
 * the same-origin passthrough instead. On the server (build, sitemap, route
 * handlers) there is no origin to be same as, so call the API directly.
 */
export function publicApiBaseUrl(): string {
  return typeof window === 'undefined' ? API_BASE_URL : '/api/proxy/public';
}

/**
 * Fetch approved apps for the public marketplace
 * Cached and doesn't require authentication
 */
export async function getApprovedApps(): Promise<{
  plugins: Array<{
    id: string;
    name: string;
    description: string;
    author: string;
    image: string;
    category: string;
    installs: number;
    rating_avg: number;
    rating_count: number;
    capabilities: string[];
    created_at: string;
    is_paid?: boolean;
    price?: number;
    payment_plan?: 'one_time' | 'monthly_recurring' | null;
    is_popular?: boolean;
  }>;
  stats: Array<{
    id: string;
    money: number;
  }>;
}> {
  try {
    // Cache for 5 minutes
    const response = await fetch(
      `${publicApiBaseUrl()}/v1/approved-apps?include_reviews=true`,
    );

    if (!response.ok) {
      console.error('Failed to fetch approved apps:', response.status);
      return { plugins: [], stats: [] };
    }

    const data = await response.json();

    // Transform the data to include capabilities as an array
    return {
      plugins: data.plugins || data || [],
      stats: data.stats || [],
    };
  } catch (error) {
    console.error('Error fetching approved apps:', error);
    return { plugins: [], stats: [] };
  }
}

/**
 * Fetch a single app by ID for the public detail page
 * Fetches all apps and finds the matching one (since individual endpoint doesn't exist)
 * Cached and doesn't require authentication
 */
export async function getAppById(appId: string): Promise<{
  id: string;
  name: string;
  description: string;
  author: string;
  image: string;
  category: string;
  installs: number;
  rating_avg: number;
  rating_count: number;
  capabilities: string[];
  created_at: string;
  is_paid?: boolean;
  price?: number;
  payment_plan?: 'one_time' | 'monthly_recurring' | null;
  is_popular?: boolean;
  reviews?: Array<{
    id: string;
    user_name: string;
    rating: number;
    review: string;
    created_at: string;
  }>;
} | null> {
  try {
    // Fetch all approved apps and find the one by ID
    const { plugins } = await getApprovedApps();
    const app = plugins.find((p) => p.id === appId);
    return app || null;
  } catch (error) {
    console.error('Error fetching app:', error);
    return null;
  }
}

/**
 * Transform raw API data to Plugin format with Set for capabilities
 */
export function transformToPlugin(raw: {
  id: string;
  name: string;
  description: string;
  author: string;
  image: string;
  category: string;
  installs: number;
  rating_avg: number;
  rating_count: number;
  capabilities: string[];
  created_at: string | null;
  is_paid?: boolean;
  price?: number;
  payment_plan?: 'one_time' | 'monthly_recurring' | null;
  is_popular?: boolean;
}): {
  id: string;
  name: string;
  description: string;
  author: string;
  image: string;
  category: string;
  installs: number;
  rating_avg: number;
  rating_count: number;
  capabilities: Set<string>;
  created_at: string | null;
  is_paid?: boolean;
  price?: number;
  payment_plan?: 'one_time' | 'monthly_recurring' | null;
  is_popular?: boolean;
} {
  return {
    ...raw,
    capabilities: new Set(raw.capabilities || []),
  };
}

// ============================================================================
// V2 API Types and Functions
// ============================================================================

/**
 * V2 API type definitions for paginated app responses
 */

export interface V2PaginationInfo {
  total: number;
  count: number;
  offset: number;
  limit: number;
  hasNext: boolean;
  hasPrevious: boolean;
  links: {
    next: string | null;
    previous: string | null;
  };
}

export interface V2AppData {
  id: string;
  name: string;
  description: string;
  author: string;
  image: string;
  category: string;
  installs: number;
  rating_avg: number;
  rating_count: number;
  capabilities: string[];
  created_at: string | null;
  is_paid?: boolean;
  price?: number;
  payment_plan?: 'one_time' | 'monthly_recurring' | null;
  is_popular?: boolean;
  approved?: boolean;
  status?: string;
  uid?: string | null;
  private?: boolean;
  enabled?: boolean;
  trigger_workflow_memories?: boolean;
  score?: number;
  proactive_notification?: any;
  external_integration?: any;
  username?: string;
  connected_accounts?: any[];
  chat_tools?: any[];
  thumbnails?: any[];
  thumbnail_urls?: string[];
  is_influencer?: boolean;
  is_user_paid?: boolean;
  payment_link?: string | null;
}

export interface V2CapabilityGroup {
  capability: {
    id: string;
    title: string;
  };
  data: V2AppData[];
  pagination: V2PaginationInfo;
}

export interface V2AppsResponse {
  groups: V2CapabilityGroup[];
  meta: {
    capabilities: Array<{
      id: string;
      title: string;
    }>;
    groupCount: number;
    limit: number;
    offset: number;
  };
}

// The API pages every group at the same offset. Use its maximum page size to
// avoid repeating a full upstream catalog lookup for each capability.
export async function getAppsV2(
  includeReviews = false,
  offset = 0,
  signal?: AbortSignal,
): Promise<V2AppsResponse> {
  const params = new URLSearchParams({ limit: '100', offset: String(offset) });
  if (includeReviews) params.set('include_reviews', 'true');
  const response = await fetch(`${publicApiBaseUrl()}/v2/apps?${params}`, { signal });
  if (!response.ok) throw new Error(`Marketplace request failed (${response.status})`);

  const page: V2AppsResponse = await response.json();
  if (
    !Array.isArray(page.groups) ||
    page.meta?.offset !== offset ||
    !Number.isSafeInteger(page.meta.limit) ||
    page.meta.limit <= 0 ||
    page.groups.some(
      (group) =>
        !Array.isArray(group.data) || typeof group.pagination?.hasNext !== 'boolean',
    )
  ) {
    throw new Error('Invalid marketplace page');
  }
  return page;
}
