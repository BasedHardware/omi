// One PostHog project for the renderer's product events and the main process's
// health counts. The key is a publishable client key, safe to embed.
// The host is fixed to the CSP connect-src allowlist in the renderer HTML; an
// override that differs would fail silently.
export const POSTHOG_HOST = 'https://us.i.posthog.com'
export const POSTHOG_KEY =
  (import.meta.env.VITE_POSTHOG_KEY as string | undefined) ||
  'phc_z3qUFhGUgYIOMYnfxVSrLmYISQvbgph8iREQv3sez3Y'
