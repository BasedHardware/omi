import type { AdminIdentity } from "@/lib/auth";

export class GoAffProRateLimit extends Error {
  constructor(readonly seconds: number) {
    super("GoAffPro is temporarily limiting requests.");
  }
}

// The store integration uses "pending" while the public GoAffPro schema
// names this field "amount". Normalize once for reads AND transfer preflight.
export function pendingRows(rows: unknown) {
  if (!Array.isArray(rows)) throw new Error("Missing pending payouts");
  const ids = new Set<number>();
  return rows.map((row) => {
    const id = Number(row?.affiliate_id);
    if (
      !Number.isSafeInteger(id) ||
      id <= 0 ||
      ids.has(id) ||
      !/^\d+$/.test(String(row?.affiliate_id))
    ) {
      throw new Error("Invalid affiliate in pending payouts");
    }
    ids.add(id);
    const balance = money(row.pending ?? row.amount);
    if (
      balance == null ||
      (row.pending != null &&
        row.amount != null &&
        money(row.amount) !== balance)
    ) {
      throw new Error("Ambiguous pending balance");
    }
    return {
      affiliate_id: id,
      pending: balance,
      total_earned: money(row.total_earned),
      total_paid: money(row.total_paid),
      name: row.name || `Affiliate #${id}`,
      email: row.email,
      ref_code: row.ref_code,
      payment_method: row.payment_method,
      payment_details_data: row.payment_details_data,
      amounts: row.amounts,
    };
  });
}

function money(value: unknown) {
  if (value == null) return null;
  if (typeof value === "string" && /^-?\d+(?:\.\d+)?$/.test(value.trim()))
    value = Number(value);
  if (typeof value !== "number" || !Number.isFinite(value))
    throw new Error("Invalid payout amount");
  return value;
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
  error: GoAffProRateLimit,
  holds?: import("./affiliate-payout-claims").PayoutHold[]
) {
  return auth.json(
    {
      error: error.message,
      retry_after: error.seconds,
      ...(holds ? { payout_holds: holds } : {}),
      transfer_started: false,
    },
    { status: 429, headers: { "Retry-After": String(error.seconds) } }
  );
}
