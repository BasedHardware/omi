import { useCallback, useEffect, useRef } from "react";

/**
 * One instance per independently updated part of the screen. Keep the same
 * check across every await in a lookup or a write followed by a read. Starting
 * a new selection (including Back) supersedes the old result, not the write.
 */
export function useLatestRequest() {
  const sequence = useRef(0);
  useEffect(
    () => () => {
      sequence.current++;
    },
    []
  );
  return useCallback(() => {
    const id = ++sequence.current;
    return () => sequence.current === id;
  }, []);
}
