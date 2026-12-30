'use client';

import { useCallback, useLayoutEffect, useRef } from 'react';

/**
 * Only the latest request for this selection may commit. Leaving a selection
 * retires its claims permanently, even if the same selection is reopened.
 * Use separate owners for operations that can finish independently.
 */
export function useRequestOwner<K>(key: K): () => () => boolean {
  const generation = useRef(0);
  useLayoutEffect(
    () => () => {
      generation.current++;
    },
    [key],
  );

  return useCallback(() => {
    const request = ++generation.current;
    return () => request === generation.current;
  }, []);
}
