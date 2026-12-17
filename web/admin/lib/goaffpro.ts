import type { AdminIdentity } from "@/lib/auth";

export class GoAffProRateLimit extends Error {
  constructor(readonly seconds: number) {
    super("GoAffPro is temporarily limiting requests.");
  }
}

// Bounded, single-line provider text for server logs only. Never echo it to
// the browser: the operator message is chosen by the route.
function providerText(value: unknown) {
  if (typeof value !== "string") return undefined;
  const text = value
    .replace(/[\u0000-\u001f\u007f]+/g, " ")
    .trim()
    .slice(0, 200);
  return text || undefined;
}

export class GoAffProError extends Error {
  readonly permissionDenied: boolean;
  constructor(
    message: string,
    readonly providerMessage?: string,
    status?: number
  ) {
    super(message);
    this.permissionDenied =
      status === 401 ||
      status === 403 ||
      /permission/i.test(providerMessage || "");
  }
}

export const GOAFFPRO_PERMISSION_MESSAGE =
  "GoAffPro API token lacks permission for affiliate payouts. Check token scopes in GoAffPro.";

export const GOAFFPRO_ROSTER_PERMISSION_MESSAGE =
  "GoAffPro API token lacks permission for the affiliate roster. Check token scopes in GoAffPro.";

// Safe log text: a provider envelope message or our own error message, never
// request headers or tokens.
export function errorSummary(error: unknown) {
  if (error instanceof GoAffProError)
    return error.providerMessage
      ? `${error.message}: ${error.providerMessage}`
      : error.message;
  if (error instanceof Error)
    return providerText(`${error.name}: ${error.message}`) || error.name;
  return "unknown error";
}

// Normalize exact USD values only. Rounding each line independently can make
// commissions with a different total look like the approved payout.
export function usdCents(value: unknown) {
  if (typeof value !== "number" && typeof value !== "string") return null;
  const parts = /^(-?\d+)(?:\.(\d{1,2})0*)?$/.exec(String(value));
  if (!parts) return null;
  const cents = Number(parts[1] + (parts[2] || "").padEnd(2, "0"));
  return Number.isSafeInteger(cents) ? cents : null;
}

// GoAffPro reports commissions and balances with up to 4 decimals. Parse the
// decimal text exactly into integer micro-dollars (1e-6) without float math.
// Exponent forms (String(1e-7) === "1e-7"), more than 6 significant decimals,
// NaN and unsafe integers are invalid. Signed values are kept for adjustments.
export function usdMicros(value: unknown) {
  if (typeof value !== "number" && typeof value !== "string") return null;
  const parts = /^(-?\d+)(?:\.(\d{1,6})0*)?$/.exec(String(value));
  if (!parts) return null;
  const micros = Number(parts[1] + (parts[2] || "").padEnd(6, "0"));
  return Number.isSafeInteger(micros) ? micros : null;
}

// The cents Stripe can send for an exact balance: always round down.
export function payableCents(micros: number) {
  return (micros - (((micros % 10_000) + 10_000) % 10_000)) / 10_000;
}

// The store integration uses "pending" while the public GoAffPro schema
// names this field "amount". Normalize once for reads AND transfer preflight.
export function pendingRows(rows: unknown) {
  if (!Array.isArray(rows)) throw new Error("Missing pending payouts");
  const ids = new Set<number>();
  return rows.map((row) => {
    const id = Number(row?.affiliate_id);
    if (
      !["number", "string"].includes(typeof row?.affiliate_id) ||
      !Number.isSafeInteger(id) ||
      id <= 0 ||
      ids.has(id) ||
      !/^\d+$/.test(String(row?.affiliate_id))
    ) {
      throw new Error("Invalid affiliate in pending payouts");
    }
    ids.add(id);
    const micros = usdMicros(row.pending ?? row.amount);
    if (
      micros === null ||
      usdMicros(micros / 1_000_000) !== micros ||
      (row.pending != null &&
        row.amount != null &&
        usdMicros(row.amount) !== micros)
    ) {
      throw new Error("Ambiguous pending balance");
    }
    const cents = payableCents(micros);
    return {
      affiliate_id: id,
      // What Stripe will send (rounded down to whole cents), shown to operators.
      pending: cents / 100,
      payable_cents: cents,
      // GoAffPro's exact balance, for the unpaid-transaction preflight and receipt.
      pending_micros: micros,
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
  if (!res.ok) {
    const data = await res.json().catch(() => null);
    throw new GoAffProError(
      `GoAffPro returned HTTP ${res.status}`,
      providerText(data?.error),
      res.status
    );
  }
  const data = await res.json();
  // A provider may return an HTTP 200 error envelope alongside stale rows.
  if (
    data?.error ||
    (data?.success !== undefined &&
      ![true, 1, "true", "1"].includes(data.success))
  ) {
    throw new GoAffProError(
      "GoAffPro reported an unsuccessful operation",
      providerText(data?.error)
    );
  }
  return data;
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
