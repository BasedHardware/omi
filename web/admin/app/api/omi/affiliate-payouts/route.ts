import { NextRequest, NextResponse } from "next/server";
import { getStripe, getStripeRead } from "@/lib/stripe";
import { requireScope } from "@/lib/auth";
import {
  goaffproGet,
  pendingRows,
  usdMicros,
  goaffproPost,
  GoAffProRateLimit,
  GoAffProError,
  GOAFFPRO_PERMISSION_MESSAGE,
  errorSummary,
  rateLimitResponse,
} from "@/lib/goaffpro";
import {
  openClaims,
  reservePayout,
  PayoutConflict,
  type PayoutHold,
} from "@/lib/affiliate-payout-claims";
export const dynamic = "force-dynamic";

// Never select a destination by field order or infer ownership from an
// account ID alone. The affiliate application sets affiliate_id on Connect.
function destination(details: unknown) {
  try {
    const data = typeof details === "string" ? JSON.parse(details) : details;
    if (!data || typeof data !== "object" || Array.isArray(data)) return null;
    const ids = Object.values(data).filter(
      (value): value is string =>
        typeof value === "string" && /^acct_[a-zA-Z0-9]+$/.test(value)
    );
    return ids.length === 1 ? ids[0] : null;
  } catch {
    return null;
  }
}

async function verifiedDestination(id: string, affiliate: number) {
  const account = await getStripeRead().accounts.retrieve(id);
  return (
    account.id === id &&
    account.metadata?.affiliate_id === String(affiliate) &&
    account.charges_enabled === true &&
    account.details_submitted === true &&
    account.payouts_enabled === true &&
    account.capabilities?.transfers === "active"
  );
}

// The cutoff must describe the same calendar date on every server.
function payoutCutoff() {
  const today = new Date();
  return new Date(Date.UTC(today.getUTCFullYear(), today.getUTCMonth() - 1, 0))
    .toISOString()
    .slice(0, 10);
}

function parseTrafficSource(landingPage: string): {
  source: string;
  isAd: boolean;
} {
  if (!landingPage) return { source: "direct", isAd: false };
  try {
    const url = new URL(landingPage);
    const params = url.searchParams;
    if (
      params.get("gad_source") ||
      params.get("gclid") ||
      params.get("gad_campaignid")
    ) {
      return { source: "Google Ads", isAd: true };
    }
    if (params.get("fbclid") || params.get("fb_action_ids")) {
      return { source: "Facebook Ads", isAd: true };
    }
    if (params.get("utm_source")) {
      const medium = params.get("utm_medium") || "";
      const isAd = ["cpc", "ppc", "paid", "ad", "ads"].includes(
        medium.toLowerCase()
      );
      return { source: params.get("utm_source")!, isAd };
    }
  } catch {
    // Invalid URL
  }
  return { source: "organic", isAd: false };
}

export async function GET(request: NextRequest) {
  const authResult = await requireScope(request, "finance:read");
  if (authResult instanceof NextResponse) return authResult;

  let holds: PayoutHold[] = [];
  let action = "pending";
  try {
    const { searchParams } = new URL(request.url);
    action = searchParams.get("action") || "pending";

    // Load attribution only when an operator inspects an affiliate. Loading
    // every order feed at once exhausted the quota needed to confirm payouts.
    if (action === "orders") {
      const id = searchParams.get("affiliate_id");
      if (!id || !/^\d+$/.test(id)) {
        return authResult.json({ error: "Invalid affiliate" }, { status: 400 });
      }
      const result = await goaffproGet(
        `/admin/orders?affiliate_id=${id}&status=approved&fields=id,conversion_details&limit=50`
      );
      if (!Array.isArray(result.orders)) throw new Error("Missing orders");
      let adOrders = 0;
      for (const order of result.orders) {
        if (
          parseTrafficSource(order.conversion_details?.landing_page || "").isAd
        )
          adOrders++;
      }
      return authResult.json({
        total_orders: result.total_results ?? result.orders.length,
        ad_orders: adOrders,
        organic_orders: result.orders.length - adOrders,
      });
    }

    if (action === "pending") {
      // Check the shared ledger even for users who opened a fresh browser.
      holds = await openClaims();
      const blocked = new Set(holds.map((h) => h.affiliate_id));
      // Get pending payouts with affiliate details
      // upto = last day of 2 months ago (30-day cooldown + payout at start of month)
      // e.g. In May → March 31, In April → Feb 28, In July → May 31
      const upto = payoutCutoff();

      const pendingRes = await goaffproGet(
        `/admin/payments/pending?upto=${upto}`
      );
      const pending = pendingRows(pendingRes.pending);

      // Keep the pending list to a single GoAffPro request.
      const enriched = await Promise.all(
        pending
          .filter(
            (p) => p.payable_cents >= 1000 && !blocked.has(p.affiliate_id)
          )
          .map(async (p) => {
            let stripeAccountId = destination(p.payment_details_data);
            if (stripeAccountId) {
              try {
                if (
                  !(await verifiedDestination(stripeAccountId, p.affiliate_id))
                )
                  stripeAccountId = null;
              } catch {
                stripeAccountId = null;
              }
            }
            return {
              affiliate_id: p.affiliate_id,
              name: p.name,
              email: p.email,
              ref_code: p.ref_code,
              pending_amount: p.pending,
              total_earned: p.total_earned,
              total_paid: p.total_paid,
              payment_method: p.payment_method,
              stripe_account_id: stripeAccountId,
              total_orders: null,
              ad_orders: null,
              organic_orders: null,
              sales_commission: p.amounts?.sales_commission || 0,
            };
          })
      );

      // Sort by pending amount descending
      enriched.sort(
        (a: { pending_amount: number }, b: { pending_amount: number }) =>
          b.pending_amount - a.pending_amount
      );

      return authResult.json({ affiliates: enriched, payout_holds: holds });
    }

    return authResult.json({ error: "Invalid action" }, { status: 400 });
  } catch (error) {
    if (error instanceof GoAffProRateLimit)
      return rateLimitResponse(authResult, error, holds);
    console.error(
      `[affiliate-payouts] GET ${action} failed: ${errorSummary(error)}`
    );
    const permissionDenied =
      error instanceof GoAffProError && error.permissionDenied;
    return authResult.json(
      {
        error: permissionDenied
          ? GOAFFPRO_PERMISSION_MESSAGE
          : "Unable to load payout information. Try refreshing.",
        ...(permissionDenied ? { permission_denied: true } : {}),
        payout_holds: holds,
      },
      { status: 502 }
    );
  }
}

export async function POST(request: NextRequest) {
  const authResult = await requireScope(request, "finance:write");
  if (authResult instanceof NextResponse) return authResult;

  let transferStarted = false;
  try {
    const body = await request.json();
    const { action } = body;

    if (action === "transfer") {
      const { affiliate_id } = body;

      if (!Number.isSafeInteger(affiliate_id) || affiliate_id < 1) {
        return authResult.json(
          { error: "affiliate_id is required" },
          { status: 400 }
        );
      }

      // Same 2-month-ago cutoff as the GET handler
      const upto = payoutCutoff();

      // Re-fetch pending amount and Stripe account server-side (never trust client)
      const pendingRes = await goaffproGet(
        `/admin/payments/pending?affiliate_id=${affiliate_id}&upto=${upto}`
      );
      const pendingEntry = pendingRows(pendingRes.pending).find(
        (entry) => entry.affiliate_id === affiliate_id
      );
      if (!pendingEntry || pendingEntry.payable_cents < 1000) {
        return authResult.json(
          { error: "No pending amount above minimum threshold" },
          { status: 400 }
        );
      }

      const amount = pendingEntry.pending;
      const cents = pendingEntry.payable_cents;
      const stripeAccountId = destination(pendingEntry.payment_details_data);
      if (!stripeAccountId) {
        return authResult.json(
          { error: "Affiliate has no Stripe account connected" },
          { status: 400 }
        );
      }

      // The server determines the payment. A changed confirmation must be
      // reviewed again rather than silently paying a different destination or amount.
      if (
        body.expected_amount !== amount ||
        body.expected_destination !== stripeAccountId
      ) {
        return authResult.json(
          {
            error: "Payout details changed. Refresh and review again.",
            transfer_started: false,
          },
          { status: 409 }
        );
      }

      // Verify the account exists and is onboarded on our Stripe platform

      try {
        if (!(await verifiedDestination(stripeAccountId, affiliate_id))) {
          return authResult.json(
            { error: "Cannot verify this affiliate’s Stripe destination" },
            { status: 400 }
          );
        }
      } catch {
        return authResult.json(
          {
            error: "Unable to verify the Stripe account.",
            transfer_started: false,
          },
          { status: 502 }
        );
      }

      // Check the exact transactions BEFORE Stripe. A throttled lookup must
      // never leave us with money sent and no IDs available for reconciliation.
      const unpaid = await goaffproGet(
        `/admin/payments/transactions/unpaid?affiliate_id=${affiliate_id}&upto=${upto}`
      );
      if (!Array.isArray(unpaid.transactions))
        throw new Error("Missing unpaid transactions");
      const txIds = new Set<number>();
      // Sum GoAffPro's exact amounts; Stripe receives the total rounded down.
      let unpaidMicros = 0;
      for (const tx of unpaid.transactions) {
        const txId = Number(tx.tx_id);
        const txMicros = usdMicros(tx.amount);
        if (
          !["number", "string"].includes(typeof tx.tx_id) ||
          !/^\d+$/.test(String(tx.tx_id)) ||
          !Number.isSafeInteger(txId) ||
          txId <= 0 ||
          txIds.has(txId) ||
          !["number", "string"].includes(typeof tx.affiliate_id) ||
          !/^\d+$/.test(String(tx.affiliate_id)) ||
          Number(tx.affiliate_id) !== affiliate_id ||
          tx.currency !== "USD" ||
          txMicros === null ||
          !Number.isSafeInteger(unpaidMicros + txMicros)
        ) {
          return authResult.json(
            {
              error: "Unable to verify unpaid transactions.",
              transfer_started: false,
            },
            { status: 409 }
          );
        }
        txIds.add(txId);
        unpaidMicros += txMicros;
      }
      if (!txIds.size || unpaidMicros !== pendingEntry.pending_micros) {
        return authResult.json(
          {
            error: "Payout transactions changed. Refresh and review again.",
            transfer_started: false,
          },
          { status: 409 }
        );
      }

      // Reserve the whole batch before crossing the Stripe boundary. There
      // is no fall-through to an unprotected transfer on a storage failure.
      const stripe = getStripe();
      const reservation = await reservePayout({
        affiliate_id,
        amount_cents: cents,
        transaction_ids: Array.from(txIds),
        operator_uid: authResult.uid,
        destination: stripeAccountId,
      });
      transferStarted = true;
      const transfer = await stripe.transfers.create(
        {
          amount: cents,
          currency: "usd",
          destination: stripeAccountId,
          metadata: {
            affiliate_id: String(affiliate_id),
            payout_key: reservation.key,
          },
        },
        { idempotencyKey: reservation.key }
      );

      // 2. Record the confirmed transfer against the preflighted transactions.
      // A missing acknowledgement requires reconciliation, never another transfer.
      try {
        await reservation.recordTransfer(transfer.id);
        const receipt = await goaffproPost("/admin/payments/transactions/pay", {
          items: [
            {
              affiliate_id: Number(affiliate_id),
              // GoAffPro's own exact balance, not the rounded-down transfer.
              amount: pendingEntry.pending_micros / 1_000_000,
              tx_ids: Array.from(txIds),
              payment_method: "stripe",
              payment_note: `Stripe transfer ${transfer.id}`,
            },
          ],
        });
        // goaffproPost validates success when present. Completing a payout
        // also requires an explicit acknowledgement.
        if (receipt?.success === undefined) {
          throw new Error("GoAffPro did not confirm payment");
        }
        await reservation.complete(transfer.id);
      } catch (markError) {
        console.error(
          `[affiliate-payouts] POST transfer ${
            transfer.id
          } sent but not recorded: ${errorSummary(markError)}`
        );
        return authResult.json({
          ...(markError instanceof GoAffProRateLimit
            ? { retry_after: markError.seconds }
            : {}),
          success: true,
          partial: true,
          transfer_id: transfer.id,
          warning:
            "Stripe sent the transfer. Verify both records before taking action. Transfer ID: " +
            transfer.id,
        });
      }

      return authResult.json({
        success: true,
        transfer_id: transfer.id,
      });
    }

    return authResult.json({ error: "Invalid action" }, { status: 400 });
  } catch (error) {
    if (!transferStarted) {
      if (error instanceof PayoutConflict)
        return authResult.json(
          {
            error:
              "This payout has already been submitted or is awaiting review.",
            review_required: true,
            transfer_started: false,
          },
          { status: 409 }
        );
      if (error instanceof GoAffProRateLimit)
        return rateLimitResponse(authResult, error);
      console.error(
        `[affiliate-payouts] POST preflight failed: ${errorSummary(error)}`
      );
      const permissionDenied =
        error instanceof GoAffProError && error.permissionDenied;
      return authResult.json(
        {
          error: permissionDenied
            ? GOAFFPRO_PERMISSION_MESSAGE
            : "Could not verify payout details.",
          ...(permissionDenied ? { permission_denied: true } : {}),
          transfer_started: false,
        },
        { status: 502 }
      );
    }
    console.error(
      `[affiliate-payouts] POST transfer status unknown: ${errorSummary(error)}`
    );
    return authResult.json(
      { error: "Transfer status unknown. Check Stripe before paying again." },
      { status: 500 }
    );
  }
}
