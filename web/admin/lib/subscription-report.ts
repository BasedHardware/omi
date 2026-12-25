/** Fields shared by the finance table and the CSV. Never include Stripe metadata. */
export interface SubscriptionRow {
  id: string;
  status: string;
  created: number;
  customer: { id: string; name: string | null; email: string | null };
  items: {
    data: Array<{
      id: string;
      quantity: number | null;
      current_period_start: number;
      current_period_end: number;
      price: {
        id: string;
        unit_amount: number | null;
        unit_amount_decimal: string | null;
        currency: string;
        recurring: { interval: string; interval_count: number } | null;
      };
    }>;
  };
}

export interface SubscriptionsResponse {
  subscriptions: SubscriptionRow[];
  has_more: boolean;
  next_page: string | null;
}

export function matchesSubscription(row: SubscriptionRow, search: string) {
  const term = search.trim().toLowerCase();
  return (
    !term ||
    [row.id, row.customer.email, row.customer.name].some((field) =>
      field?.toLowerCase().includes(term)
    )
  );
}
