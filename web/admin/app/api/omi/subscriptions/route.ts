import { NextRequest, NextResponse } from "next/server";
import type Stripe from "stripe";
import { requireScope } from "@/lib/auth";
import { getStripeRead } from "@/lib/stripe";
import type { SubscriptionRow } from "@/lib/subscription-report";
export const dynamic = "force-dynamic";

const statuses = new Set<string>([
  "active",
  "all",
  "canceled",
  "ended",
  "incomplete",
  "incomplete_expired",
  "past_due",
  "paused",
  "trialing",
  "unpaid",
] satisfies Stripe.SubscriptionListParams.Status[]);

async function subscriptionRow(
  stripe: Stripe,
  subscription: Stripe.Subscription
): Promise<SubscriptionRow> {
  const customer = subscription.customer;
  // The list can embed only the first page of a subscription's items.
  const items: Stripe.SubscriptionItem[] = [];
  const seen = new Set<string>();
  let page = subscription.items;
  while (true) {
    if (
      typeof page.has_more !== "boolean" ||
      (!page.data.length && (items.length || page.has_more))
    ) {
      throw new Error("Incomplete item page");
    }
    for (const item of page.data) {
      if (!item.id || seen.has(item.id) || !item.price?.id)
        throw new Error("Invalid subscription item");
      seen.add(item.id);
      items.push(item);
    }
    if (!page.has_more) break;
    const after = items.at(-1)?.id;
    if (!after) throw new Error("Missing item cursor");
    page = await stripe.subscriptionItems.list({
      subscription: subscription.id,
      starting_after: after,
      limit: 100,
    });
  }
  const contact =
    typeof customer === "string" || customer.deleted ? null : customer;
  return {
    id: subscription.id,
    customer: {
      id: typeof customer === "string" ? customer : customer.id,
      email: contact?.email ?? null,
      name: contact?.name ?? null,
    },
    status: subscription.status,
    created: subscription.created,
    items: {
      data: items.map((item) => ({
        id: item.id,
        current_period_start: item.current_period_start,
        current_period_end: item.current_period_end,
        quantity: item.quantity ?? null,
        price: {
          id: item.price.id,
          unit_amount: item.price.unit_amount,
          unit_amount_decimal: item.price.unit_amount_decimal,
          currency: item.price.currency,
          recurring: item.price.recurring && {
            interval: item.price.recurring.interval,
            interval_count: item.price.recurring.interval_count,
          },
        },
      })),
    },
  };
}

export async function GET(request: NextRequest) {
  const authResult = await requireScope(request, "finance:read");
  if (authResult instanceof NextResponse) return authResult;

  try {
    const { searchParams } = new URL(request.url);
    const startingAfter = searchParams.get("starting_after");
    const endingBefore = searchParams.get("ending_before");
    // Stripe's default omits canceled subscriptions, even on our All page.
    const status = searchParams.get("status") || "all";
    const limit = Number(searchParams.get("limit") ?? 100);
    if (
      !Number.isInteger(limit) ||
      limit < 1 ||
      limit > 100 ||
      !statuses.has(status) ||
      (startingAfter && endingBefore)
    ) {
      return authResult.json(
        { error: "Invalid subscription filters" },
        { status: 400 }
      );
    }
    const stripe = getStripeRead();
    const params: Stripe.SubscriptionListParams = {
      limit,
      expand: ["data.customer", "data.items.data.price"],
      status: status as Stripe.SubscriptionListParams.Status,
    };
    if (startingAfter) params.starting_after = startingAfter;
    if (endingBefore) params.ending_before = endingBefore;

    const subscriptions = await stripe.subscriptions.list(params);
    const rows: SubscriptionRow[] = [];
    for (const sub of subscriptions.data) {
      rows.push(await subscriptionRow(stripe, sub));
    }

    return authResult.json(
      {
        subscriptions: rows,
        viewer: authResult.uid,
        total: rows.length,
        has_more: subscriptions.has_more,
        has_previous: !!endingBefore,
        next_page: subscriptions.has_more ? rows.at(-1)?.id : null,
        previous_page: rows[0]?.id ?? null,
      },
      { headers: { "Cache-Control": "private, no-store" } }
    );
  } catch {
    return authResult.json(
      { error: "Failed to fetch subscriptions" },
      { status: 502 }
    );
  }
}
