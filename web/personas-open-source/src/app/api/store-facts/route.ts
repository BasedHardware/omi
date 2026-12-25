import { NextResponse } from 'next/server';
import Redis from 'ioredis';
import { integrationMemoriesUrl } from '@/lib/server/omi-integration-url.mjs';
import { authorizeUid, boundedMemories } from '@/lib/server/request-auth.mjs';

// ... Redis client config ...

interface PostBody {
  uid: string;
  memories: string[];
}

export async function POST(req: Request) {
  const connectedRedis = false;
  try {
    console.log('[store-facts] Received request');
    const { uid, memories: rawMemories } = (await req.json()) as PostBody;
    console.log(
      `[store-facts] Processing request for UID: ${uid}, Memories count: ${rawMemories?.length}`,
    );

    const denied = await authorizeUid(req, uid, {
      apiKey: process.env.NEXT_PUBLIC_FIREBASE_API_KEY,
    });
    if (denied) {
      console.warn(`[store-facts] Rejected request: ${denied.status}`);
      return NextResponse.json({ error: denied.error }, { status: denied.status });
    }

    const memories = boundedMemories(rawMemories);
    if (!memories) {
      console.warn('[store-facts] Invalid memories for UID:', uid);
      return NextResponse.json({ error: 'Invalid request body' }, { status: 400 });
    }

    const appId = process.env.OMI_APP_ID || process.env.NEXT_PUBLIC_OMI_APP_ID;
    const apiKey = process.env.OMI_API_KEY || process.env.NEXT_PUBLIC_OMI_API_KEY;

    if (!appId || !apiKey) {
      console.error('[store-facts] OMI_APP_ID or OMI_API_KEY missing!');
      return NextResponse.json({ error: 'Server misconfiguration' }, { status: 500 });
    }

    // The Omi integration API exposes memories/facts via /user/memories
    // (POST), validated against integration-public-openapi.json. The legacy
    // /user/facts path did not exist on the backend.
    const url = integrationMemoriesUrl(appId, uid);
    const headers = {
      Authorization: `Bearer ${apiKey}`,
      'Content-Type': 'application/json',
    } as const;
    console.log(`[store-facts] OMI API Endpoint: ${url}`);

    const results: { text: string; success: boolean; status?: number; error?: string }[] =
      [];

    for (const memory of memories) {
      const payload = JSON.stringify({ text: memory, text_source: 'other' });
      console.log(`[store-facts] Sending memory to OMI: ${memory.length} chars`);
      try {
        const res = await fetch(url, {
          method: 'POST',
          headers,
          body: payload,
        });

        console.log(`[store-facts] OMI API Response Status for memory: ${res.status}`);
        if (!res.ok) {
          const errorText = await res.text();
          console.error(`[store-facts] OMI API Error (${res.status}): ${errorText}`);
          results.push({
            text: memory.substring(0, 50),
            success: false,
            status: res.status,
            error: errorText,
          });
        } else {
          results.push({
            text: memory.substring(0, 50),
            success: true,
            status: res.status,
          });
        }
      } catch (fetchErr: any) {
        console.error(
          `[store-facts] Fetch error sending memory to OMI: ${fetchErr.message}`,
          fetchErr,
        );
        results.push({
          text: memory.substring(0, 50),
          success: false,
          error: fetchErr.message,
        });
      }
    }

    console.log(
      `[store-facts] Finished processing memories: ${
        results.filter((result) => result.success).length
      }/${results.length} saved`,
    );
    return NextResponse.json({ results });
  } catch (err: any) {
    console.error('[store-facts] Unexpected error in route handler:', err);
    return NextResponse.json({ error: 'Unknown server error' }, { status: 500 });
  }
}
