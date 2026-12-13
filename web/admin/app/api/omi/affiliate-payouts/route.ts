import { NextRequest, NextResponse } from "next/server";
import { requireScope } from "@/lib/auth";
import {
  goaffproGet,
  goaffproPost,
  GoAffProRateLimit,
  rateLimitResponse,
} from "@/lib/goaffpro";
export const dynamic = "force-dynamic";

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

  try {
    const { searchParams } = new URL(request.url);
    const action = searchParams.get("action") || "pending";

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
      // Get pending payouts with affiliate details
      // upto = last day of 2 months ago (30-day cooldown + payout at start of month)
      // e.g. In May → March 31, In April → Feb 28, In July → May 31
      const now = new Date();
      const lastDayTwoMonthsAgo = new Date(
        now.getFullYear(),
        now.getMonth() - 1,
        0
      );
      const upto = lastDayTwoMonthsAgo.toISOString().split("T")[0];

      const pendingRes = await goaffproGet(
        `/admin/payments/pending?upto=${upto}`
      );
      const pending = pendingRes.pending;
      if (!Array.isArray(pending)) throw new Error("Missing pending payouts");

      // Keep the pending list to a single GoAffPro request.
      const enriched = await Promise.all(
        pending
          .filter((p: { pending: number }) => p.pending >= 10) // minimum payout
          .map(
            async (p: {
              affiliate_id: number;
              name: string;
              email: string;
              pending: number;
              total_earned: number;
              total_paid: number;
              payment_method: string;
              payment_details_data: string;
              ref_code: string;
              amounts: { sales_commission: number; mlm_reward: number };
            }) => {
              // Check if affiliate has a valid Stripe account on our platform
              let stripeAccountId: string | null = null;
              let stripeVerified = false;
              try {
                const details =
                  typeof p.payment_details_data === "string"
                    ? JSON.parse(p.payment_details_data)
                    : p.payment_details_data || {};
                for (const val of Object.values(details)) {
                  if (typeof val === "string" && val.startsWith("acct_")) {
                    stripeAccountId = val;
                    break;
                  }
                }
              } catch {
                // Parse failed
              }

              // Verify the account actually exists on our Stripe platform
              if (stripeAccountId) {
                try {
                  const stripe = (await import("@/lib/stripe")).getStripeRead();
                  const account = await stripe.accounts.retrieve(
                    stripeAccountId
                  );
                  stripeVerified = !!(
                    account.charges_enabled && account.details_submitted
                  );
                  if (!stripeVerified) {
                    stripeAccountId = null; // Account exists but onboarding incomplete
                  }
                } catch {
                  stripeAccountId = null; // Verification unavailable
                }
              }

              return {
                affiliate_id: Number(p.affiliate_id),
                name: p.name,
                email: p.email,
                ref_code: p.ref_code,
                pending_amount: Number(p.pending),
                total_earned: p.total_earned,
                total_paid: p.total_paid,
                payment_method: p.payment_method,
                stripe_account_id: stripeAccountId,
                total_orders: null,
                ad_orders: null,
                organic_orders: null,
                sales_commission: p.amounts?.sales_commission || 0,
              };
            }
          )
      );

      // Sort by pending amount descending
      enriched.sort(
        (a: { pending_amount: number }, b: { pending_amount: number }) =>
          b.pending_amount - a.pending_amount
      );

      return authResult.json({ affiliates: enriched });
    }

    return authResult.json({ error: "Invalid action" }, { status: 400 });
  } catch (error) {
    if (error instanceof GoAffProRateLimit)
      return rateLimitResponse(authResult, error);
    return authResult.json(
      { error: "Unable to load payout information. Try refreshing." },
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
      const now = new Date();
      const lastDayTwoMonthsAgo = new Date(
        now.getFullYear(),
        now.getMonth() - 1,
        0
      );
      const upto = lastDayTwoMonthsAgo.toISOString().split("T")[0];

      // Re-fetch pending amount and Stripe account server-side (never trust client)
      const pendingRes = await goaffproGet(
        `/admin/payments/pending?affiliate_id=${affiliate_id}&upto=${upto}`
      );
      const pendingEntry = (pendingRes.pending || []).find(
        (entry: { affiliate_id: number | string }) =>
          Number(entry.affiliate_id) === affiliate_id
      );
      const amount = Number(pendingEntry?.pending);
      if (!pendingEntry || !Number.isFinite(amount) || amount < 10) {
        return authResult.json(
          { error: "No pending amount above minimum threshold" },
          { status: 400 }
        );
      }

      // Extract Stripe account ID from affiliate's payment details
      let stripeAccountId: string | null = null;
      try {
        const details =
          typeof pendingEntry.payment_details_data === "string"
            ? JSON.parse(pendingEntry.payment_details_data)
            : pendingEntry.payment_details_data || {};
        for (const val of Object.values(details)) {
          if (typeof val === "string" && (val as string).startsWith("acct_")) {
            stripeAccountId = val as string;
            break;
          }
        }
      } catch {
        // Parse failed
      }

      if (!stripeAccountId) {
        return authResult.json(
          { error: "Affiliate has no Stripe account connected" },
          { status: 400 }
        );
      }

      // The server determines the payment. A changed confirmation must be
      // reviewed again rather than silently paying a different destination or amount.
      if (
        (body.expected_amount !== undefined &&
          body.expected_amount !== amount) ||
        (body.expected_destination !== undefined &&
          body.expected_destination !== stripeAccountId)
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
      const stripeLib = await import("@/lib/stripe");
      try {
        const account = await stripeLib
          .getStripeRead()
          .accounts.retrieve(stripeAccountId);
        if (!account.charges_enabled || !account.details_submitted) {
          return authResult.json(
            { error: "Stripe account exists but onboarding is incomplete" },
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
      let unpaidCents = 0;
      const cents = Math.round(amount * 100);
      for (const tx of unpaid.transactions) {
        const txId = Number(tx.tx_id);
        const txAmount = Number(tx.amount);
        if (
          !Number.isSafeInteger(txId) ||
          txId <= 0 ||
          txIds.has(txId) ||
          Number(tx.affiliate_id) !== affiliate_id ||
          tx.currency !== "USD" ||
          tx.amount == null ||
          tx.amount === "" ||
          !Number.isFinite(txAmount)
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
        unpaidCents += Math.round(txAmount * 100);
      }
      if (
        !txIds.size ||
        !Number.isSafeInteger(cents) ||
        unpaidCents !== cents
      ) {
        return authResult.json(
          {
            error: "Payout transactions changed. Refresh and review again.",
            transfer_started: false,
          },
          { status: 409 }
        );
      }

      // 1. Send Stripe Transfer with idempotency key to prevent duplicate payments.
      //    The route's only Stripe write: the full key, never the read-only client.
      const todayUtc = new Date().toISOString().slice(0, 10);
      const idempotencyKey = `affiliate_payout_${affiliate_id}_${cents}_${todayUtc}`;
      const stripe = stripeLib.getStripe();
      transferStarted = true;
      const transfer = await stripe.transfers.create(
        {
          amount: cents,
          currency: "usd",
          destination: stripeAccountId,
          metadata: { affiliate_id: String(affiliate_id) },
        },
        { idempotencyKey }
      );

      // 2. Record the confirmed transfer against the preflighted transactions.
      // A missing acknowledgement requires reconciliation, never another transfer.
      try {
        const receipt = await goaffproPost("/admin/payments/transactions/pay", {
          items: [
            {
              affiliate_id: Number(affiliate_id),
              amount,
              tx_ids: Array.from(txIds),
              payment_method: "stripe",
              payment_note: `Stripe transfer ${transfer.id}`,
            },
          ],
        });
        if (
          (receipt?.success !== 1 && receipt?.success !== true) ||
          receipt.error
        ) {
          throw new Error("GoAffPro did not confirm payment");
        }
      } catch (markError) {
        return authResult.json({
          ...(markError instanceof GoAffProRateLimit
            ? { retry_after: markError.seconds }
            : {}),
          success: true,
          partial: true,
          transfer_id: transfer.id,
          warning:
            "Transfer sent but failed to mark as paid in GoAffPro. Transfer ID: " +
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
      if (error instanceof GoAffProRateLimit)
        return rateLimitResponse(authResult, error);
      return authResult.json(
        { error: "Could not verify payout details.", transfer_started: false },
        { status: 502 }
      );
    }
    return authResult.json(
      { error: "Transfer status unknown. Check Stripe before paying again." },
      { status: 500 }
    );
  }
}
