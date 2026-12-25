import { useEffect, useState } from 'react';
import { getCancelNotice } from '@/lib/api';
import { activeUntil } from '@/lib/cancelPending';

const CHECKING = 'Checking when your plan would end…';
const UNKNOWN =
  "We couldn't check when your plan would end. If you cancel, it won't renew.";
const WAIT_MS = 5000;

/**
 * The cancel dialog's text. Each time it opens, the server says whether the period is
 * unpaid; until then no end date is promised and the dialog waits, 5 seconds at most.
 */
export function useCancelNotice(
  open: boolean,
  periodEnd?: string,
): { text: string; isChecking: boolean } {
  // undefined: not answered yet. null: the plan runs to its renewal date.
  const [notice, setNotice] = useState<string | null | undefined>(undefined);

  useEffect(() => {
    if (!open) return;
    let current = true;
    const answer = (text: string | null) => {
      if (current) setNotice(text);
      current = false;
    };
    setNotice(undefined);
    const timer = setTimeout(() => answer(UNKNOWN), WAIT_MS);
    getCancelNotice().then(answer, () => answer(UNKNOWN));
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [open]);

  if (notice === undefined) return { text: CHECKING, isChecking: true };
  return { text: notice ?? activeUntil(periodEnd), isChecking: false };
}
