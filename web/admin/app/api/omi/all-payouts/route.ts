import { createHash } from "node:crypto";
import { NextRequest, NextResponse } from "next/server";
import type Stripe from "stripe";
import { getDb } from "@/lib/firebase/admin";
import { requireScope } from "@/lib/auth";
import type {
  PayoutApp,
  PayoutWithAppInfo,
  SkippedPayoutAccount,
} from "@/lib/services/omi-api/types";
import { getStripeRead } from "@/lib/stripe";

export const dynamic = "force-dynamic";

const CONCURRENCY = 4;
const MAX_LIMIT = 100;
const MAX_CURSOR_SIZE = 512;

type Boundary = {
  roster: string;
  index: number;
  created: number;
  id: string;
};

function encodeCursor(boundary: Boundary) {
  return Buffer.from(JSON.stringify(boundary)).toString("base64url");
}

function decodeCursor(raw: string): Boundary | null {
  if (raw.length > MAX_CURSOR_SIZE || !/^[A-Za-z0-9_-]+$/.test(raw))
    return null;
  try {
    const { roster, index, created, id } = JSON.parse(
      Buffer.from(raw, "base64url").toString()
    );
    if (
      typeof roster !== "string" ||
      !/^[a-f0-9]{64}$/.test(roster) ||
      !Number.isSafeInteger(index) ||
      index < 0 ||
      !Number.isSafeInteger(created) ||
      created <= 0 ||
      typeof id !== "string" ||
      !/^po_[A-Za-z0-9_]{1,240}$/.test(id)
    )
      return null;
    const boundary = { roster, index, created, id };
    return encodeCursor(boundary) === raw ? boundary : null;
  } catch {
    return null;
  }
}

async function discoverAccounts() {
  const db = getDb();
  const apps = await db
    .collection("plugins_data")
    .where("is_paid", "==", true)
    .select("name", "uid")
    .get();
  const byOwner = new Map<string, PayoutApp[]>();
  for (const doc of apps.docs) {
    const { uid, name } = doc.data();
    if (typeof uid !== "string" || !uid || uid.includes("/")) continue;
    const owned = byOwner.get(uid) ?? [];
    owned.push({
      id: doc.id,
      name: typeof name === "string" && name.trim() ? name : "Unknown App",
      uid,
    });
    byOwner.set(uid, owned);
  }

  const owners = Array.from(byOwner.keys()).sort();
  const byAccount = new Map<string, PayoutApp[]>();
  for (let offset = 0; offset < owners.length; offset += 100) {
    const refs = owners
      .slice(offset, offset + 100)
      .map((uid) => db.collection("users").doc(uid));
    const users = await db.getAll(...refs, {
      fieldMask: ["stripe_account_id"],
    });
    for (const user of users) {
      const account = user.data()?.stripe_account_id;
      if (typeof account !== "string" || !account) continue;
      const matched = byAccount.get(account) ?? [];
      matched.push(...byOwner.get(user.id)!);
      byAccount.set(account, matched);
    }
  }
  return Array.from(byAccount.keys())
    .sort()
    .map((account) => ({
      account,
      apps: byAccount
        .get(account)!
        .sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0)),
    }));
}

// Order by creation time descending, then connected account ascending, then
// Stripe's native order within that account. At a tied second, earlier accounts
// have been consumed, later ones are untouched. Only the boundary account can
// use this Stripe ID. No list of customer account IDs travels in the cursor.
function accountParams(
  index: number,
  limit: number,
  cursor: Boundary | null
): Stripe.PayoutListParams {
  if (!cursor) return { limit };
  if (index === cursor.index) return { limit, starting_after: cursor.id };
  return {
    limit,
    created:
      index < cursor.index ? { lt: cursor.created } : { lte: cursor.created },
  };
}

function row(p: Stripe.Payout, apps: PayoutApp[]): PayoutWithAppInfo {
  const {
    id,
    amount,
    arrival_date,
    automatic,
    created,
    currency,
    description,
    failure_message,
    livemode,
    method,
    status,
    type,
  } = p;
  return {
    payout: {
      id,
      amount,
      arrival_date,
      automatic,
      created,
      currency,
      description,
      failure_message,
      livemode,
      method,
      status,
      type,
    },
    apps,
  };
}

export async function GET(request: NextRequest) {
  const auth = await requireScope(request, "finance:read");
  if (auth instanceof NextResponse) return auth;
  const reply = (body: unknown, status = 200) =>
    auth.json(body, {
      status,
      headers: { "Cache-Control": "private, no-store" },
    });
  const params = new URL(request.url).searchParams;
  const raw = params.get("cursor");
  const cursor = raw === null ? null : decodeCursor(raw);
  const size = params.get("limit") ?? "50";
  const limit = Number(size);
  if (
    !/^[1-9]\d{0,2}$/.test(size) ||
    limit > MAX_LIMIT ||
    params.has("starting_after") ||
    params.getAll("cursor").length > 1 ||
    params.getAll("limit").length > 1 ||
    (raw !== null && !cursor)
  ) {
    return reply({ error: "Invalid page request. Refresh payouts." }, 400);
  }
  try {
    const accounts = await discoverAccounts();
    // Keep every discovered account's position fixed, even when its read
    // fails. Filtering this roster would shift the cursor's tie-break order.
    const roster = createHash("sha256")
      .update(JSON.stringify([auth.uid, accounts]))
      .digest("hex");
    if (
      cursor &&
      (cursor.roster !== roster || cursor.index >= accounts.length)
    ) {
      return reply({ error: "Connected apps changed. Refresh payouts." }, 409);
    }
    if (!accounts.length)
      return reply({ payouts: [], nextCursor: null, partial: false });
    const stripe = getStripeRead();
    const skippedAccounts: SkippedPayoutAccount[] = [];
    let providerHasMore = false;
    type Candidate = {
      payout: Stripe.Payout;
      index: number;
      lastKnown: boolean;
    };
    let candidates: Candidate[] = [];
    for (let start = 0; start < accounts.length; start += CONCURRENCY) {
      const batch = await Promise.allSettled(
        accounts
          .slice(start, start + CONCURRENCY)
          .map(async ({ account }, offset) => {
            const index = start + offset;
            const page = await stripe.payouts.list(
              accountParams(index, limit, cursor),
              { stripeAccount: account }
            );
            if (
              !Array.isArray(page.data) ||
              typeof page.has_more !== "boolean" ||
              (page.has_more && !page.data.length)
            )
              throw new Error("Incomplete payout page");
            return page;
          })
      );
      batch.forEach((result, offset) => {
        const index = start + offset;
        if (result.status === "rejected") {
          const { account, apps } = accounts[index];
          skippedAccounts.push({
            account,
            apps: apps.map(({ id, name }) => ({ id, name })),
          });
          return;
        }
        const page = result.value;
        providerHasMore ||= page.has_more;
        page.data.forEach((payout, i) =>
          candidates.push({
            payout,
            index,
            lastKnown: page.has_more && i === page.data.length - 1,
          })
        );
      });
      // Keep only the next page plus one lookahead. Stable sort preserves
      // Stripe's order for ties, even when payout IDs are not chronological.
      candidates.sort(
        (a, b) => b.payout.created - a.payout.created || a.index - b.index
      );
      candidates = candidates.slice(0, limit + 1);
    }

    if (skippedAccounts.length === accounts.length) {
      return reply(
        {
          payouts: [],
          nextCursor: null,
          partial: false,
          failedAccounts: skippedAccounts.length,
          error: "Could not load all payout sources.",
        },
        502
      );
    }

    // Never cross the end of a short provider page which still has more.
    const cutoff = candidates.findIndex((c) => c.lastKnown);
    const visible = candidates.slice(
      0,
      cutoff < 0 ? limit : Math.min(limit, cutoff + 1)
    );
    const last = visible.at(-1);
    const nextCursor =
      last && (providerHasMore || candidates.length > visible.length)
        ? encodeCursor({
            roster,
            index: last.index,
            created: last.payout.created,
            id: last.payout.id,
          })
        : null;
    return reply({
      payouts: visible.map(({ payout, index }) =>
        row(payout, accounts[index].apps)
      ),
      nextCursor,
      partial: skippedAccounts.length > 0,
      ...(skippedAccounts.length > 0 && {
        failedAccounts: skippedAccounts.length,
        skippedAccounts,
      }),
    });
  } catch {
    return reply({ error: "Could not load payout sources." }, 502);
  }
}
