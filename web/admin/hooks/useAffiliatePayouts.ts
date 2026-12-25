"use client";

import { useState, useEffect, useCallback, useRef } from "react";
import { formatCurrency } from "@/lib/utils";
import type { PayoutHold } from "@/lib/affiliate-payout-claims";
import {
  AffiliateReadError,
  useAffiliateRequests,
} from "@/hooks/useAffiliateRequests";

export interface AffiliatePayout {
  affiliate_id: number;
  name: string;
  email: string;
  ref_code: string;
  pending_amount: number;
  total_earned: number | null;
  total_paid: number | null;
  payment_method: string;
  stripe_account_id: string | null;
  total_orders: number | null;
  ad_orders: number | null;
  organic_orders: number | null;
  sales_commission: number;
}

type Outcome = { message: string; needsReview: boolean };

export function useAffiliatePayouts() {
  const { fetchWithAuth, token, read, seconds, paused, wait } =
    useAffiliateRequests();
  const [affiliates, setAffiliates] = useState<AffiliatePayout[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [ordersLoading, setOrdersLoading] = useState<number | null>(null);
  const [ordersError, setOrdersError] = useState<number | null>(null);
  const [transferring, setTransferring] = useState<number | null>(null);
  const [requiresRefresh, setRequiresRefresh] = useState(false);
  const [localOutcomes, setOutcomes] = useState<Record<number, Outcome>>({});
  const [holds, setHolds] = useState<PayoutHold[]>([]);
  const outcomes = { ...localOutcomes };
  for (const hold of holds) {
    const receipt = hold.transfer_id
      ? `Stripe transfer ${hold.transfer_id}`
      : "Transfer status unknown";
    const when = new Date(hold.opened_at).toLocaleString();
    outcomes[hold.affiliate_id] = {
      needsReview: true,
      message: `Affiliate #${hold.affiliate_id} · ${formatCurrency(
        hold.amount_cents / 100
      )} · ${when}. ${receipt}. Check Stripe and GoAffPro. Do not pay again.`,
    };
  }
  const sending = useRef(false);
  const generation = useRef(0);

  const loadPayouts = useCallback(async () => {
    if (!token || sending.current) return;
    const request = ++generation.current;
    setLoading(true);
    setError(null);
    setOrdersError(null);
    try {
      const data = await read("/api/omi/affiliate-payouts?action=pending");
      if (!Array.isArray(data.affiliates))
        throw new Error("Missing affiliate list");
      if (request === generation.current) {
        setAffiliates(data.affiliates);
        setHolds(Array.isArray(data.payout_holds) ? data.payout_holds : []);
        setRequiresRefresh(false);
      }
    } catch (failure) {
      if (request === generation.current) {
        if (
          failure instanceof AffiliateReadError &&
          Array.isArray(failure.holds)
        ) {
          setHolds(failure.holds);
        }
        setAffiliates([]);
        setError(
          failure instanceof AffiliateReadError && failure.permissionDenied
            ? failure.message
            : "Pending payouts are unavailable. Refresh to check the latest balances."
        );
      }
    } finally {
      if (request === generation.current) setLoading(false);
    }
  }, [token, read]);

  useEffect(() => {
    loadPayouts();
  }, [loadPayouts]);

  const loadOrders = async (id: number) => {
    if (paused() || ordersLoading !== null) return;
    const request = generation.current;
    setOrdersLoading(id);
    setOrdersError(null);
    try {
      const stats = await read(
        `/api/omi/affiliate-payouts?action=orders&affiliate_id=${id}`
      );
      if (request === generation.current) {
        const { total_orders, ad_orders, organic_orders } = stats;
        setAffiliates((rows) =>
          rows.map((row) =>
            row.affiliate_id === id
              ? { ...row, total_orders, ad_orders, organic_orders }
              : row
          )
        );
      }
    } catch {
      if (request === generation.current) setOrdersError(id);
    } finally {
      setOrdersLoading(null);
    }
  };

  // A missing response is not a failed transfer. Keep that row out of the
  // actionable queue even if a later manual refresh still lists it as unpaid.
  const transfer = async (row: AffiliatePayout) => {
    const id = row.affiliate_id;
    if (
      sending.current ||
      paused() ||
      requiresRefresh ||
      outcomes[id] ||
      !token
    )
      return;
    const amount = formatCurrency(row.pending_amount);
    sending.current = true;
    setTransferring(id);
    let outcome: Outcome = {
      message: `Transfer status unknown for ${row.name} (${amount}). Check Stripe and GoAffPro before paying again.`,
      needsReview: true,
    };
    try {
      const response = await fetchWithAuth("/api/omi/affiliate-payouts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          action: "transfer",
          affiliate_id: id,
          expected_amount: row.pending_amount,
          expected_destination: row.stripe_account_id,
        }),
      });
      const result = await response.json().catch(() => null);
      if (response.status === 429 || result?.retry_after) {
        wait(result?.retry_after ?? response.headers.get("Retry-After"));
      }
      if (response.status === 409 && result?.review_required) {
        setOutcomes((previous) => ({
          ...previous,
          [id]: {
            needsReview: true,
            message: `A payout for ${row.name} is in progress or has already been submitted. Check Stripe and GoAffPro. Do not pay again.`,
          },
        }));
        return;
      }
      if (!response.ok && result?.transfer_started === false) {
        if (response.status === 429)
          return "No transfer started. Wait, then review the payout again.";
        if (
          result?.permission_denied === true &&
          typeof result?.error === "string"
        )
          return result.error;
        setRequiresRefresh(true);
        return response.status === 409
          ? "Payout details changed. Refresh and review before transferring."
          : "No transfer started. Refresh to verify payout details.";
      }
      if (
        response.status === 400 ||
        response.status === 401 ||
        response.status === 403
      ) {
        setRequiresRefresh(true);
        return "Transfer unavailable. Refresh and check the account and payout details.";
      }
      if (
        response.ok &&
        result?.success &&
        typeof result.transfer_id === "string" &&
        result.transfer_id
      ) {
        outcome = {
          needsReview: !!result.partial,
          message: result.partial
            ? `Stripe sent ${amount} to ${row.name} (${result.transfer_id}). Reconcile it in GoAffPro. Do not pay again.`
            : `${amount} sent to ${row.name} (${result.transfer_id}).`,
        };
      }
    } catch {
      // A transport failure can occur after Stripe accepted the request.
    } finally {
      sending.current = false;
      setTransferring(null);
    }
    setOutcomes((previous) => ({ ...previous, [id]: outcome }));
  };

  return {
    affiliates: affiliates.filter((row) => !outcomes[row.affiliate_id]),
    outcomes,
    requiresRefresh,
    loading,
    error,
    seconds,
    refresh: loadPayouts,
    transfer,
    transferring,
    ordersLoading,
    ordersError,
    loadOrders,
  };
}
