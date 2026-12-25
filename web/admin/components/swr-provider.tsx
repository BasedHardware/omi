"use client";

import { SWRConfig } from "swr";
import { ReactNode, useEffect } from "react";
import { useAuth } from "@/components/auth-provider";

const legacyKeys = [1, 2, 3, 4, 5].map(
  (version) => `omi-admin-swr-cache-v${version}`
);

export function SWRProvider({ children }: { children: ReactNode }) {
  const { user } = useAuth();

  useEffect(() => {
    try {
      const storage = window.localStorage;
      for (const key of legacyKeys) storage.removeItem(key);

      // A tab still running the previous release can write its cache again.
      const onStorage = (event: StorageEvent) => {
        if (
          event.storageArea === storage &&
          event.key &&
          legacyKeys.includes(event.key)
        ) {
          try {
            storage.removeItem(event.key);
          } catch {
            // Storage may become unavailable mid-session.
          }
        }
      };
      window.addEventListener("storage", onStorage);
      return () => window.removeEventListener("storage", onStorage);
    } catch {
      // Storage may be disabled. The active cache uses memory only.
    }
  }, []);

  return (
    <SWRConfig
      key={user?.uid}
      value={{
        provider: () => new Map(),
        errorRetryCount: 3,
        errorRetryInterval: 3000,
        dedupingInterval: 5000,
        revalidateOnReconnect: true,
        // Navigation within the same session can paint from the in-memory cache.
        revalidateOnMount: true,
        revalidateIfStale: true,
        onErrorRetry: (error, _key, _config, revalidate, { retryCount }) => {
          // Don't retry on auth errors — re-login is needed
          if (error?.status === 401 || error?.status === 403) return;
          if (retryCount >= 3) return;
          // Exponential backoff: 2s, 4s, 8s
          setTimeout(
            () => revalidate({ retryCount }),
            Math.min(1000 * 2 ** retryCount, 30000)
          );
        },
      }}
    >
      {children}
    </SWRConfig>
  );
}
