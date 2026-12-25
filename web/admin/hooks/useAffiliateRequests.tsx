"use client";

import React, {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { useAuthFetch } from "@/hooks/useAuthToken";

import type { PayoutHold } from "@/lib/affiliate-payout-claims";

export class AffiliateReadError extends Error {
  constructor(
    message: string,
    readonly holds?: PayoutHold[],
    readonly permissionDenied = false
  ) {
    super(message);
  }
}

// Both tabs use the same upstream quota. Hold a single deadline across tab
// changes. Expiry only unlocks controls, it never replays a transfer.
function useRequests() {
  const { token, fetchWithAuth } = useAuthFetch();
  const deadline = useRef(0);
  const [seconds, setSeconds] = useState(0);
  const paused = useCallback(() => Date.now() < deadline.current, []);
  const wait = useCallback((delay: unknown) => {
    const retry = Number(delay);
    const ms =
      Number.isFinite(retry) && retry > 0 ? Math.ceil(retry) * 1000 : 30000;
    deadline.current = Math.max(deadline.current, Date.now() + ms);
    setSeconds(Math.ceil((deadline.current - Date.now()) / 1000));
  }, []);
  const cooling = seconds > 0;
  useEffect(() => {
    if (!cooling) return;
    const tick = window.setInterval(() => {
      setSeconds(
        Math.max(0, Math.ceil((deadline.current - Date.now()) / 1000))
      );
    }, 1000);
    return () => window.clearInterval(tick);
  }, [cooling]);

  const request = useCallback(
    async (url: string) => {
      if (paused())
        throw new Error("Affiliate data is unavailable. Refresh to try again.");
      const response = await fetchWithAuth(url);
      const data = await response.json().catch(() => null);
      if (response.status === 429) {
        wait(data?.retry_after ?? response.headers.get("Retry-After"));
        throw new AffiliateReadError(
          "Affiliate data is unavailable. Refresh to try again.",
          data?.payout_holds
        );
      }
      if (!response.ok || !data) {
        const permissionDenied =
          data?.permission_denied === true && typeof data?.error === "string";
        throw new AffiliateReadError(
          permissionDenied
            ? data.error
            : "Unable to load affiliate data. Try refreshing.",
          data?.payout_holds,
          permissionDenied
        );
      }
      return data;
    },
    [fetchWithAuth, paused, wait]
  );

  // Coalesce only concurrent identical reads for this session. A manual
  // refresh after completion always goes back to the server.
  const read = useMemo(() => {
    const requests = new Map<string, ReturnType<typeof request>>();
    return (url: string) => {
      if (!token)
        return Promise.reject(new Error("Sign in to view affiliates."));
      const current = requests.get(url);
      if (current) return current;
      const pending = request(url).finally(() => requests.delete(url));
      requests.set(url, pending);
      return pending;
    };
  }, [request, token]);

  return { read, token, seconds, paused, wait, fetchWithAuth };
}

const AffiliateRequests = createContext<ReturnType<typeof useRequests> | null>(
  null
);

export function AffiliateRequestsProvider({
  children,
}: {
  children: React.ReactNode;
}) {
  const value = useRequests();
  return (
    <AffiliateRequests.Provider value={value}>
      {value.seconds > 0 && (
        <div
          role="status"
          className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-4 py-3 text-sm"
        >
          GoAffPro is limiting requests. Please wait {value.seconds}s before
          trying again.
        </div>
      )}
      {children}
    </AffiliateRequests.Provider>
  );
}

export function useAffiliateRequests() {
  const value = useContext(AffiliateRequests);
  if (!value) throw new Error("Affiliate requests need the shared provider");
  return value;
}
