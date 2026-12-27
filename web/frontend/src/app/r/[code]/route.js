import { sharedApiUrl } from '../../../lib/shared-api-url.mjs';

const headers = {
  'Cache-Control': 'private, no-store',
  'Referrer-Policy': 'no-referrer',
  'X-Robots-Tag': 'noindex, nofollow',
};

export async function GET(_request, { params }) {
  const { code } = await params;
  // Only the API authenticates the invitation. Never pass through query parameters.
  if (!/^ref1\.[A-Za-z0-9_-]{2,171}\.[A-Za-z0-9_-]{43}$/.test(code)) {
    return new Response(null, { status: 404, headers });
  }

  const base = process.env.API_URL;
  if (!base || !URL.canParse(base) || new URL(base).protocol !== 'https:') {
    return new Response(null, { status: 503, headers });
  }
  return new Response(null, {
    status: 302,
    headers: { ...headers, Location: sharedApiUrl(base, 'r', code) },
  });
}
