import { authorizeUid } from './request-auth.mjs';

const defaultApps = ['01JQJNSV0X8EN7HF0CP1JZ6MS4', '01JQ6XEB4SNXAN5642HGZ0CY4C'];

export async function enablePlugins(req, fetchImpl = fetch) {
  const body = await req.json().catch(() => null);
  const denied = await authorizeUid(req, body?.uid, {
    apiKey: process.env.NEXT_PUBLIC_FIREBASE_API_KEY,
    fetchImpl,
  });
  if (denied) return Response.json({ error: denied.error }, { status: denied.status });

  // Onboarding can retry an install, but only the review UI can renew access.
  try {
    const results = await Promise.all(
      defaultApps.map((id) =>
        fetchImpl(`https://api.omi.me/v1/apps/enable?app_id=${id}`, {
          method: 'POST',
          headers: { Authorization: req.headers.get('authorization') },
          redirect: 'error',
          signal: AbortSignal.timeout(15000),
        }),
      ),
    );
    const failed = results.find((response) => !response.ok);
    if (failed) {
      return Response.json(
        { error: 'Failed to enable plugins' },
        { status: failed.status },
      );
    }
    return Response.json({ success: true });
  } catch {
    return Response.json({ error: 'Failed to enable plugins' }, { status: 502 });
  }
}
