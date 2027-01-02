import { moonshineJson } from '@tschk/moonshine-next/server';

const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL || 'https://api.omi.me';

const FORWARDED_RESPONSE_HEADERS = [
  'X-Omi-Memory-Canonical-Lifecycle-Exposed',
  'X-Omi-Memory-Default-Delete-Supported',
  'X-Omi-Memory-Device-Scope-Supported',
  'X-Omi-Memory-Next-Cursor',
  'X-Omi-List-Truncated',
  'X-Omi-Conversation-Page-Size',
  'X-Omi-Has-More',
];

// Identical for every caller, so safe for shared caches.
const STATIC_REFERENCE_PATHS = new Set(['v1/app-categories', 'v1/app-capabilities']);

function forwardedResponseHeaders(response: Response, initial?: HeadersInit): Headers {
  const headers = new Headers(initial);
  for (const name of FORWARDED_RESPONSE_HEADERS) {
    const value = response.headers.get(name);
    if (value !== null) {
      headers.set(name, value);
    }
  }
  return headers;
}

/**
 * API Proxy to avoid CORS issues during development
 * Forwards requests from /api/proxy/* to https://api.omi.me/*
 */
export async function GET(request: Request) {
  return handleRequest(request);
}

export async function POST(request: Request) {
  return handleRequest(request);
}

export async function PUT(request: Request) {
  return handleRequest(request);
}

export async function PATCH(request: Request) {
  return handleRequest(request);
}

export async function DELETE(request: Request) {
  return handleRequest(request);
}

async function handleRequest(request: Request) {
  try {
    const requestUrl = new URL(request.url);
    const path = requestUrl.pathname.slice('/api/proxy/'.length);
    const searchParams = requestUrl.searchParams.toString();
    const url = `${API_BASE_URL}/${path}${searchParams ? `?${searchParams}` : ''}`;

    // Get auth header from incoming request
    const authHeader = request.headers.get('Authorization');

    if (!authHeader) {
      return moonshineJson({ error: 'Authorization header required' }, { status: 401 });
    }

    // Check if this is a multipart form data request
    const contentType = request.headers.get('content-type') || '';
    const isMultipart = contentType.includes('multipart/form-data');

    // Build headers - don't set Content-Type for multipart (let fetch set it with boundary)
    const headers: HeadersInit = {
      Authorization: authHeader,
    };

    if (
      request.method === 'GET' &&
      /^v1\/conversations\/[^/]+$/.test(path) &&
      !requestUrl.searchParams.has('status_poll') &&
      request.headers.get('X-Omi-Recording-Detail') === '1'
    ) {
      headers['X-Omi-Recording-Detail'] = '1';
    }

    // Forward custom headers for FCM token registration and create retries
    const appPlatform = request.headers.get('X-App-Platform');
    const deviceIdHash = request.headers.get('X-Device-Id-Hash');
    const idempotencyKey = request.headers.get('Idempotency-Key');
    if (appPlatform) {
      headers['X-App-Platform'] = appPlatform;
    }
    if (deviceIdHash) {
      headers['X-Device-Id-Hash'] = deviceIdHash;
    }
    if (idempotencyKey) {
      headers['Idempotency-Key'] = idempotencyKey;
    }

    if (!isMultipart && request.method !== 'GET') {
      headers['Content-Type'] = 'application/json';
    }

    const fetchOptions: RequestInit = {
      method: request.method,
      headers,
    };

    // Include body for POST/PUT/PATCH/DELETE requests
    if (
      request.method === 'POST' ||
      request.method === 'PUT' ||
      request.method === 'PATCH' ||
      request.method === 'DELETE'
    ) {
      if (isMultipart) {
        // For multipart, forward the FormData directly
        const formData = await request.formData();
        fetchOptions.body = formData;
      } else {
        const body = await request.text();
        if (body) {
          fetchOptions.body = body;
        }
      }
    }

    const response = await fetch(url, fetchOptions).catch((error: unknown) => {
      // Search is a read despite using POST. Only replay its buffered request
      // when Bun reports a reset before the upstream response headers arrived.
      if (
        path === 'v1/conversations/search' &&
        request.method === 'POST' &&
        typeof fetchOptions.body === 'string' &&
        !request.signal.aborted &&
        error instanceof Error &&
        'code' in error &&
        error.code === 'ECONNRESET'
      ) {
        return fetch(url, fetchOptions);
      }
      throw error;
    });

    // Handle 204 No Content responses (common for DELETE)
    if (response.status === 204) {
      return new Response(null, { status: 204 });
    }

    // Get response data
    const responseContentType = response.headers.get('content-type');

    // Handle download/streaming responses (e.g., data export) — pass body through without buffering
    const contentDisposition = response.headers.get('content-disposition');
    if (contentDisposition) {
      const downloadHeaders = forwardedResponseHeaders(response, {
        'Content-Type': responseContentType || 'application/octet-stream',
        'Content-Disposition': contentDisposition,
      });
      if (
        path.startsWith('v1/sync/audio/') &&
        response.headers.get('cache-control') === 'private, no-store'
      ) {
        downloadHeaders.set('Cache-Control', 'private, no-store');
      }
      if (
        path === 'v1/users/export' &&
        requestUrl.searchParams.get('stream') === 'true'
      ) {
        for (const name of ['Cache-Control', 'X-Accel-Buffering']) {
          const value = response.headers.get(name);
          if (value !== null) downloadHeaders.set(name, value);
        }
      }
      return new Response(response.body, {
        status: response.status,
        headers: downloadHeaders,
      });
    }

    // Handle JSON responses
    if (responseContentType?.includes('application/json')) {
      const data = await response.json();

      const cacheHeaders: HeadersInit = {};
      if (response.ok && STATIC_REFERENCE_PATHS.has(path)) {
        cacheHeaders['Cache-Control'] =
          'public, max-age=3600, stale-while-revalidate=86400';
      } else if (path === 'v1/app/plans') {
        // The plan list depends on the caller's uid.
        cacheHeaders['Cache-Control'] = 'private, no-store';
      }

      return moonshineJson(data, {
        status: response.status,
        headers: forwardedResponseHeaders(response, cacheHeaders),
      });
    }

    // Default: stream the body through untouched. Reading it as text would
    // decode binary payloads (e.g. /v1/static-map PNGs) as UTF-8 and corrupt them.
    const passthroughHeaders: HeadersInit = {
      'Content-Type': responseContentType || 'text/plain',
    };
    const cacheControl = response.headers.get('cache-control');
    if (cacheControl) {
      passthroughHeaders['Cache-Control'] = cacheControl;
    }
    return new Response(response.body, {
      status: response.status,
      headers: forwardedResponseHeaders(response, passthroughHeaders),
    });
  } catch (error) {
    console.error('Proxy error:', error);
    return moonshineJson({ error: 'Proxy request failed' }, { status: 500 });
  }
}
