import { useCallback, useState } from 'react';
import { cacheSession } from '@/lib/cache';
import { useToast } from './Toast';

type ShowToast = ReturnType<typeof useToast>['showToast'];

/** `useToast` for signed-in screens: its toasts end with the sign-in that mounted it. */
export function useSessionToast(): { showToast: ShowToast } {
  const { showToast } = useToast();
  const [isCurrentSession] = useState(cacheSession);
  const showSessionToast = useCallback<ShowToast>(
    (...toast) => {
      if (isCurrentSession()) showToast(...toast);
    },
    [showToast, isCurrentSession],
  );
  return { showToast: showSessionToast };
}
