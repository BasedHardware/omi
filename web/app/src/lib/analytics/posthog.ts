import posthog from 'posthog-js';

import { omiFlagEnabled, resetOmiFlags } from '@/lib/omiFlags';

const POSTHOG_KEY =
  process.env.NEXT_PUBLIC_POSTHOG_KEY ||
  'phc_xUxO7ovj7ckqMu2GhFltKeNM1EtVOSS6rnVhRH5ClIl';
const POSTHOG_HOST = process.env.NEXT_PUBLIC_POSTHOG_HOST || 'https://us.i.posthog.com';

let isInitialized = false;
let flagOwnerId: string | undefined;
// Events from before auth first answers, null afterwards. The SDK starts only then,
// because the identity it stored in this browser may belong to a sign-in that has ended.
let heldEvents: Parameters<typeof posthog.capture>[] | null = [];

/** Forget a stored identity that is not `userId`'s, then send what was held. */
function setIdentity(userId?: string, person?: Record<string, string>) {
  const held = heldEvents ?? [];
  heldEvents = null;
  if (!isInitialized) return;
  const stored = posthog.get_property('$user_id');
  if (stored && stored !== userId) posthog.reset();
  if (userId) posthog.identify(userId, person);
  for (const event of held) posthog.capture(...event);
}

export const PostHogManager = {
  init() {
    try {
      if (isInitialized || typeof window === 'undefined' || !POSTHOG_KEY) return;
      posthog.init(POSTHOG_KEY, {
        api_host: POSTHOG_HOST,
        advanced_disable_feature_flags: true,
        autocapture: false,
        capture_pageview: false,
        persistence: 'localStorage',
        person_profiles: 'identified_only',
      });
      isInitialized = true;
    } catch {
      isInitialized = false;
    }
  },
  /** The auth provider calls this or `reset` on every auth change, before anything renders. */
  identify(userId: string, properties?: { name?: string; email?: string }) {
    try {
      if (typeof window === 'undefined') return;
      if (flagOwnerId !== userId) {
        resetOmiFlags();
        flagOwnerId = userId;
      }
      this.init();
      const person: Record<string, string> = { Platform: 'web' };
      if (properties?.name) person.name = properties.name;
      if (properties?.email) person.email = properties.email;
      setIdentity(userId, person);
    } catch {
      // Analytics must not block the caller.
    }
  },
  track(event: string, properties?: Record<string, unknown>) {
    try {
      if (typeof window === 'undefined') return;
      if (isInitialized) posthog.capture(event, properties);
      else heldEvents?.push([event, properties, { timestamp: new Date() }]);
    } catch {
      // A throwing capture must not block checkout.
    }
  },
  /** Omi is the only flag authority; missing or unavailable reads fail closed. */
  async isFeatureEnabled(flag: string, timeoutMs = 2000): Promise<boolean> {
    try {
      return (await omiFlagEnabled(flag, { timeoutMs })) ?? false;
    } catch {
      return false;
    }
  },
  pageView(pageName: string) {
    this.track(`${pageName} Page Viewed`);
  },
  /** Nobody is signed in. */
  reset() {
    try {
      if (typeof window === 'undefined') return;
      this.init();
      resetOmiFlags();
      flagOwnerId = undefined;
      setIdentity();
    } catch {
      // Analytics must not block the caller.
    }
  },
  setUserProperty(key: string, value: unknown) {
    try {
      if (typeof window === 'undefined') return;
      if (!isInitialized) return;
      posthog.setPersonProperties({ [key]: value });
    } catch {
      // Analytics must not block the caller.
    }
  },
};
