import { useRef } from 'react';
import { createCheckoutSession } from '@/lib/api';

/** Annual Pro cannot accept unfiltered codes on Stripe's hosted page. */
export function useCheckoutCode(busy: boolean) {
  const input = useRef<HTMLInputElement>(null);

  function startCheckout(priceId: string) {
    // A hidden field (e.g. on reactivation) must never send an old code.
    const code = input.current?.value.trim();
    return code ? createCheckoutSession(priceId, code) : createCheckoutSession(priceId);
  }

  const field = (
    <label className="block space-y-1.5 text-sm text-text-secondary">
      <span>Promotion code (optional)</span>
      <input
        ref={input}
        type="text"
        disabled={busy}
        autoComplete="off"
        spellCheck={false}
        className="w-full rounded-xl border border-bg-quaternary bg-bg-tertiary px-3 py-2 text-text-primary focus:border-text-secondary focus:outline-none"
      />
    </label>
  );

  return { field, startCheckout };
}
