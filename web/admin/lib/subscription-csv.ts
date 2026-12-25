import {
  matchesSubscription,
  type SubscriptionRow,
} from "./subscription-report";

const columns = [
  "subscription_id",
  "status",
  "customer_name",
  "customer_email",
  "created_utc",
  "item_id",
  "price_id",
  "interval",
  "interval_count",
  "quantity",
  "currency",
  "unit_amount_minor",
  "period_start_utc",
  "period_end_utc",
];

// Quote every cell, including embedded CR/LF. Neutralize formula prefixes
// even when a spreadsheet strips leading whitespace or format characters.
function cell(value: string | number | null | undefined) {
  let text = String(value ?? "");
  if (/^[\s\p{Cf}\p{Cc}]*[=+@＝＋＠－-]/u.test(text)) text = "'" + text;
  return '"' + text.replaceAll('"', '""') + '"';
}

function date(seconds: number | undefined) {
  return seconds == null ? "" : new Date(seconds * 1000).toISOString();
}

function rows(subscription: SubscriptionRow) {
  const items = subscription.items.data;
  return (items.length ? items : [undefined])
    .map(
      (item) =>
        [
          subscription.id,
          subscription.status,
          subscription.customer.name,
          subscription.customer.email,
          date(subscription.created),
          item?.id,
          item?.price.id,
          item?.price.recurring?.interval,
          item?.price.recurring?.interval_count,
          item?.quantity,
          item?.price.currency.toUpperCase(),
          item?.price.unit_amount_decimal ?? item?.price.unit_amount,
          date(item?.current_period_start),
          date(item?.current_period_end),
        ]
          .map(cell)
          .join(",") + "\r\n"
    )
    .join("");
}

interface ExportOptions {
  status: string;
  search: string;
  viewer: string;
  read: (url: string, init?: RequestInit) => Promise<Response>;
  current: () => boolean;
  progress: (scanned: number, matches: number) => void;
}

export async function subscriptionCsv({
  status,
  search,
  viewer,
  read,
  current,
  progress,
}: ExportOptions) {
  // Keep only the allowed CSV columns between pages. A partial file must
  // never become downloadable, including after a revoked role or user swap.
  const parts: BlobPart[] = ["\uFEFF", columns.join(","), "\r\n"];
  const seen = new Set<string>();
  const params = new URLSearchParams({ status, limit: "100" });
  let matches = 0;
  while (current()) {
    const response = await read("/api/omi/subscriptions?" + params, {
      cache: "no-store",
    });
    if (!current()) return;
    if (!response.ok) throw new Error("Subscription read failed");
    const page = await response.json();
    if (!current()) return;
    if (
      page.viewer !== viewer ||
      page.partial ||
      !Array.isArray(page.subscriptions) ||
      typeof page.has_more !== "boolean" ||
      (!page.has_more && page.next_page != null)
    )
      throw new Error("Invalid subscription page");
    const chunk: string[] = [];
    for (const sub of page.subscriptions as SubscriptionRow[]) {
      if (
        typeof sub.id !== "string" ||
        !sub.id ||
        seen.has(sub.id) ||
        !sub.status ||
        (status !== "all" && sub.status !== status)
      ) {
        throw new Error("Inconsistent subscription page");
      }
      seen.add(sub.id);
      if (matchesSubscription(sub, search)) {
        chunk.push(rows(sub));
        matches++;
      }
    }
    parts.push(chunk.join(""));
    progress(seen.size, matches);
    if (!page.has_more)
      return {
        matches,
        csv: new Blob(parts, { type: "text/csv;charset=utf-8" }),
      };
    if (!page.next_page || page.next_page !== page.subscriptions.at(-1)?.id) {
      throw new Error("Missing subscription cursor");
    }
    params.set("starting_after", page.next_page);
  }
}
