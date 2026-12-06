import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const createCheckoutSession = vi.fn();
const upgradeSubscription = vi.fn();

vi.mock('posthog-js', () => ({
  default: {
    init: vi.fn(),
    capture: vi.fn(),
    identify: vi.fn(),
    reset: vi.fn(),
    setPersonProperties: vi.fn(),
  },
}));

vi.mock('@/lib/api', () => ({
  getAvailablePlans: vi.fn(),
  createCheckoutSession: (...args: unknown[]) => createCheckoutSession(...args),
  upgradeSubscription: (...args: unknown[]) => upgradeSubscription(...args),
  cancelSubscription: vi.fn(),
  getCustomerPortal: vi.fn(),
  getUserSubscription: vi.fn(),
}));

import { PlansSheet } from '@/components/settings/PlansSheet';

// #27543: the subscription rows below are what GET /v1/users/me/subscription serves for an
// expired Basic cancellation (stale flag left by a plan-only correction) and for a paid plan
// whose cancellation is still pending, with BILLING_SERVED_CANCEL_FLAG_FIX on and off.
const now = Math.floor(Date.now() / 1000);
const plans = [
  {
    id: 'price_pro_month',
    plan_id: 'unlimited_v2',
    title: 'Omi Pro Monthly',
    price_string: '$29.99/mo',
    interval: 'month',
  },
  {
    id: 'price_pro_year',
    plan_id: 'unlimited_v2',
    title: 'Omi Pro Yearly',
    price_string: '$239.90/yr',
    interval: 'year',
  },
];

const expiredBasic = (served: boolean) => ({
  plan: 'basic',
  status: 'active',
  is_unlimited: false,
  cancel_at_period_end: served,
  current_price_id: undefined,
  current_period_end: now - 86400,
  features: [],
});

const pendingPaid = {
  plan: 'unlimited_v2',
  status: 'active',
  is_unlimited: true,
  cancel_at_period_end: true,
  current_price_id: 'price_pro_month',
  current_period_end: now + 86400,
  features: [],
};

function renderSheet(subscription: Record<string, unknown>) {
  render(
    <PlansSheet
      open
      onOpenChange={vi.fn()}
      onSubscriptionUpdate={vi.fn()}
      subscription={subscription as never}
      cachedPlans={plans}
    />,
  );
}

describe('PlansSheet with the served cancel flag (#27543)', () => {
  beforeEach(() => {
    createCheckoutSession.mockReset();
    upgradeSubscription.mockReset();
    createCheckoutSession.mockResolvedValue({
      url: 'https://checkout.stripe.test/session',
    });
  });

  it('expired Basic cancellation, fix on: Omi Pro Monthly starts checkout', async () => {
    renderSheet(expiredBasic(false));
    fireEvent.click(await screen.findByRole('button', { name: /Omi Pro Monthly/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Continue to Payment' }));
    await waitFor(() =>
      expect(createCheckoutSession).toHaveBeenCalledWith('price_pro_month'),
    );
    expect(screen.queryByText('Resubscribe first to change plans.')).toBeNull();
  });

  it('expired Basic cancellation, fix off: every price is refused (the reported block)', async () => {
    renderSheet(expiredBasic(true));
    fireEvent.click(await screen.findByRole('button', { name: /Omi Pro Monthly/ }));
    fireEvent.click(
      screen.getByRole('button', { name: /Continue to Payment|Resubscribe/ }),
    );
    expect(
      (await screen.findAllByText('Resubscribe first to change plans.')).length,
    ).toBeGreaterThan(0);
    expect(createCheckoutSession).not.toHaveBeenCalled();
  });

  it('genuinely pending paid cancellation still refuses another price', async () => {
    renderSheet(pendingPaid);
    fireEvent.click(await screen.findByRole('button', { name: /Omi Pro Yearly/ }));
    expect(await screen.findByText('Resubscribe first to change plans.')).toBeTruthy();
    expect(createCheckoutSession).not.toHaveBeenCalled();
    expect(upgradeSubscription).not.toHaveBeenCalled();
  });
});
