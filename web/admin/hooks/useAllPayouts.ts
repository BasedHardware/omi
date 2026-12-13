"use client";

import { useState } from "react";
import useSWR from "swr";
import type {
  AppPayoutPage,
  PayoutWithAppInfo,
} from "@/lib/services/omi-api/types";
import { authenticatedFetcher, useAuthToken } from "@/hooks/useAuthToken";

interface History {
  token: string;
  cursor: string;
  rows: PayoutWithAppInfo[];
}

export function useAllPayouts() {
  const { token, loading: authLoading } = useAuthToken();
  // The page remounts this hook on UID change. A same-user token refresh
  // must reauthorize the current page without resetting its cursor.
  const [previous, setHistory] = useState<History | null>(null);
  const url =
    "/api/omi/all-payouts" +
    (previous ? "?cursor=" + encodeURIComponent(previous.cursor) : "");
  const { data, error, isValidating, mutate } = useSWR<AppPayoutPage>(
    token ? [url, token] : null,
    authenticatedFetcher,
    {
      revalidateOnFocus: false,
      revalidateOnReconnect: false,
      shouldRetryOnError: false,
      keepPreviousData: false,
    }
  );
  const denied =
    error?.status === 401 || error?.status === 403 || (!token && !authLoading);
  const changed = error?.status === 409 || error?.status === 400;
  const partial = !error && !!data?.partial;
  const loading =
    !denied && (!token || isValidating || (data === undefined && !error));
  const invalid =
    data !== undefined &&
    (!data ||
      !Array.isArray(data.payouts) ||
      data.payouts.some(
        (item) =>
          !item?.payout?.id || !Array.isArray(item.apps) || !item.apps.length
      ) ||
      (data.nextCursor !== null &&
        (typeof data.nextCursor !== "string" ||
          !data.nextCursor ||
          data.nextCursor === previous?.cursor ||
          !data.payouts.length)));
  const failed = !!error || !!invalid || partial || denied;
  const rows = new Map<string, PayoutWithAppInfo>();
  // Do not reveal older pages under a new token until a successful scoped read.
  const authorized = previous?.token === token || (!loading && !failed);
  if (!denied && !changed && authorized) {
    for (const entry of previous?.rows ?? []) rows.set(entry.payout.id, entry);
    if (!loading && !failed)
      for (const entry of data?.payouts ?? []) rows.set(entry.payout.id, entry);
  }
  const payouts = Array.from(rows.values());
  const nextCursor = !loading && !failed ? data?.nextCursor : null;

  return {
    payouts,
    loading,
    partial,
    error: denied
      ? "Payout access is unavailable for this account."
      : changed
      ? "Payout sources changed. Refresh to start again."
      : loading
      ? null
      : partial
      ? "Some payout sources are unavailable. Retry to load this page without skipping payouts."
      : failed
      ? "Could not load this page of payouts."
      : null,
    canRetry: failed && !denied && !changed && !loading,
    retry: () => void mutate(),
    hasMore: !!nextCursor,
    loadMorePayouts: () => {
      if (token && nextCursor)
        setHistory({ token, cursor: nextCursor, rows: payouts });
    },
  };
}
