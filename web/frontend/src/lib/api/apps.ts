import { cache } from 'react';
import { connection } from 'next/server';
import envConfig from '@/src/constants/envConfig';
import { Plugin } from '@/src/app/apps/components/types';

// Store last successful response in memory
let lastSuccessfulResponse: Plugin[] | null = null;

/**
 * The approved apps, or the last list this server read. With neither it throws, and
 * `apps/error.tsx` says so: an empty list would show an empty store and call every app
 * not found.
 */
export const getApprovedApps = cache(async (): Promise<Plugin[]> => {
  try {
    const response = await fetch(
      `${envConfig.API_URL}/v1/approved-apps?include_reviews=true`,
      { next: { revalidate: 3600 }, signal: AbortSignal.timeout(15000) },
    );
    if (!response.ok) throw new Error(`Approved apps unavailable (${response.status})`);
    lastSuccessfulResponse = (await response.json()) as Plugin[];
    return lastSuccessfulResponse;
  } catch (error: unknown) {
    console.error('Failed to read the approved apps:', error);
    if (lastSuccessfulResponse) return lastSuccessfulResponse;
    // A build without the API must not fail, nor bake the failure into a static page.
    await connection();
    throw error;
  }
});

/**
 * Get a single app by ID using the cached data
 */
export const getAppById = cache(async (id: string): Promise<Plugin | undefined> => {
  const plugins = await getApprovedApps();
  return plugins.find((p) => p.id === id);
});

/**
 * Get apps by category using the cached data
 */
export const getAppsByCategory = cache(async (category: string): Promise<Plugin[]> => {
  const plugins = await getApprovedApps();
  return category === 'integration'
    ? plugins.filter(
        (plugin) =>
          Array.isArray(plugin.capabilities) &&
          plugin.capabilities.includes('external_integration'),
      )
    : plugins.filter((plugin) => plugin.category === category);
});
