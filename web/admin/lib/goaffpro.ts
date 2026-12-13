import type { AdminIdentity } from "@/lib/auth";

export class GoAffProRateLimit extends Error {
  constructor(readonly seconds: number) {
    super("GoAffPro is temporarily limiting requests.");
  }
}

function seconds(value: unknown) {
  const delay = typeof value === "string" ? Number(value) : value;
  return typeof delay === "number" && Number.isFinite(delay) && delay > 0
    ? Math.ceil(delay)
    : 0;
}

async function goaffpro(path: string, body?: unknown) {
  const res = await fetch(`https://api.goaffpro.com/v1${path}`, {
    ...(body === undefined
      ? {}
      : { method: "POST", body: JSON.stringify(body) }),
    cache: "no-store",
    headers: {
      "x-goaffpro-access-token": process.env.GOAFFPRO_ACCESS_TOKEN || "",
      "Content-Type": "application/json",
    },
  });
  if (res.status === 429) {
    const header = res.headers.get("retry-after")?.trim();
    const delay =
      header && !/^\d+$/.test(header)
        ? seconds((Date.parse(header) - Date.now()) / 1000)
        : seconds(header);
    const data = await res.json().catch(() => null);
    throw new GoAffProRateLimit(
      Math.max(delay, seconds(data?.retry_after)) || 30
    );
  }
  if (!res.ok) throw new Error(`GoAffPro returned HTTP ${res.status}`);
  return res.json();
}

export function goaffproGet(path: string) {
  return goaffpro(path);
}

export function goaffproPost(path: string, body: unknown) {
  return goaffpro(path, body);
}

// Only used before a transfer starts. A confirmed transfer needs reconciliation
// if the following GoAffPro call fails, even if the provider returns a 429.
export function rateLimitResponse(
  auth: AdminIdentity,
  error: GoAffProRateLimit
) {
  return auth.json(
    {
      error: error.message,
      retry_after: error.seconds,
      transfer_started: false,
    },
    { status: 429, headers: { "Retry-After": String(error.seconds) } }
  );
}
