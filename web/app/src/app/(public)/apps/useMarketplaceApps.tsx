'use client';

import { useEffect, useState } from 'react';
import { getAppsV2, type V2AppData } from '@/lib/api/public';

export function useMarketplaceApps(targetId?: string) {
  const [apps, setApps] = useState<V2AppData[] | null>(null);
  const [offset, setOffset] = useState<number | null>(0);
  const [failed, setFailed] = useState(false);
  const found = targetId !== undefined && apps?.some((app) => app.id === targetId);
  const loading = offset !== null && !found && !failed;

  useEffect(() => {
    if (!loading || offset === null) return;
    const controller = new AbortController();
    getAppsV2(true, offset, controller.signal)
      .then(({ groups, meta }) => {
        if (controller.signal.aborted) return;
        const page = groups.flatMap((group) => group.data);
        setApps((previous) => {
          const unique = new Map(previous?.map((app) => [app.id, app]));
          for (const app of page) {
            if (!unique.has(app.id)) unique.set(app.id, app);
          }
          return Array.from(unique.values());
        });
        const more = groups.some((group) => group.pagination.hasNext);
        setOffset(more ? offset + meta.limit : null);
      })
      .catch((error) => {
        if (controller.signal.aborted) return;
        console.error('Failed to load marketplace page', offset, error);
        setFailed(true);
      });
    return () => controller.abort();
  }, [loading, offset]);

  return { apps, loading, failed, retry: () => setFailed(false) };
}

export function MarketplaceRetry({
  retry,
  partial = false,
}: {
  retry: () => void;
  partial?: boolean;
}) {
  return (
    <div
      role="alert"
      className="fixed inset-x-0 bottom-6 z-50 mx-auto flex w-fit items-center gap-3 rounded-xl bg-neutral-900 px-4 py-3 text-sm text-white"
    >
      {partial ? 'Some apps couldn’t load.' : 'Couldn’t load apps.'}
      <button type="button" className="font-medium underline" onClick={retry}>
        Retry
      </button>
    </div>
  );
}
