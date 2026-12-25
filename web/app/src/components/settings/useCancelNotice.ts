import { useEffect, useState } from 'react';
import { getCancelNotice } from '@/lib/api';
import { activeUntil } from '@/lib/cancelPending';

/** The cancel dialog's text. Each time it opens, the server says whether the period is unpaid. */
export function useCancelNotice(open: boolean, periodEnd?: string): string {
  const [notice, setNotice] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    let current = true;
    setNotice(null);
    void getCancelNotice().then((answer) => {
      if (current) setNotice(answer);
    });
    return () => {
      current = false;
    };
  }, [open]);

  return notice ?? activeUntil(periodEnd);
}
