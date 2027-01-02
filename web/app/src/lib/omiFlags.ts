import { getClientFlags } from '@/lib/api';
import type { ClientFlag, ClientFlagsResponse } from '@/lib/omiApi.generated';

/**
 * Omi flag store answers, fetched once per page load.
 * A key the store does not list, a failed fetch, or no answer within the timeout
 * is `undefined`, so the caller applies its default.
 */
let generation = 0;
let lastGood: Map<string, ClientFlag> | null = null;
let pending: Promise<Map<string, ClientFlag> | null> | null = null;

export function loadOmiFlags(
  load: () => Promise<ClientFlagsResponse> = getClientFlags,
  { refresh = false } = {},
): Promise<Map<string, ClientFlag> | null> {
  if (!pending || refresh) {
    const owner = generation;
    const request = load()
      .then((response) => {
        if (response.version == null) throw new Error('Flags unavailable');
        const flags = new Map(response.flags.map((flag) => [flag.key, flag] as const));
        if (pending === request) lastGood = flags;
        return owner === generation ? flags : null;
      })
      .catch(() => {
        if (pending === request) pending = null; // the next read retries
        return owner === generation ? lastGood : null;
      });
    pending = request;
  }
  return pending;
}

export async function omiFlagEnabled(
  key: string,
  {
    timeoutMs = 2000,
    load,
  }: { timeoutMs?: number; load?: () => Promise<ClientFlagsResponse> } = {},
): Promise<boolean | undefined> {
  const ownerGeneration = generation;
  let timer: ReturnType<typeof setTimeout> | undefined;
  const timeout = new Promise<null>((resolve) => {
    timer = setTimeout(() => resolve(null), timeoutMs);
  });
  try {
    const flags = await Promise.race([loadOmiFlags(load), timeout]);
    return ownerGeneration === generation ? flags?.get(key)?.enabled : undefined;
  } finally {
    clearTimeout(timer);
  }
}

/** Account change: the next read fetches the new account's answers. */
export function resetOmiFlags(): void {
  generation++;
  lastGood = null;
  pending = null;
}
